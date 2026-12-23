"""Read-only SSH site inspection through the shared Tree interface.

No service probes, external connections, command execution or file writes.
Configuration and path visibility cannot demonstrate that a service is running.
"""
from __future__ import annotations

import json
import posixpath as pp
import re
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import islice

# Only these configuration directories and explicit main files are read.
# Include paths are never followed. Docker bind mounts are selected by destination.
SERVICES = [
    ('Nginx', '/etc/nginx', ('nginx.conf',), ('sites-enabled', 'conf.d', 'sites-available')),
    ('Nginx', '/usr/local/nginx/conf', ('nginx.conf',), ('conf.d', 'vhost')),
    ('宝塔 · Nginx', '/www/server/nginx/conf', ('nginx.conf',), ()),
    ('宝塔 · Nginx', '/www/server/panel/vhost/nginx', (), ('',)),
    ('GitLab · Nginx', '/var/opt/gitlab/nginx/conf', ('nginx.conf', 'gitlab-http.conf', 'gitlab-pages.conf'), ()),
    ('Apache', '/etc/apache2', ('apache2.conf',), ('sites-enabled', 'sites-available')),
    ('Apache', '/etc/httpd', ('conf/httpd.conf',), ('conf.d',)),
    ('Apache', '/usr/local/apache2/conf', ('httpd.conf', 'extra/httpd-vhosts.conf'), ()),
    ('宝塔 · Apache', '/www/server/apache/conf', ('httpd.conf',), ()),
    ('宝塔 · Apache', '/www/server/panel/vhost/apache', (), ('',)),
]
CONFIG_LIMIT = 512 * 1024
MAX_CONFIGS = 180
MAX_SITES = 100
MAX_BYTES = 12 * 1024 * 1024
WORD = re.compile(r'^[\w.-]{1,110}$')
RELATIVE = re.compile(r'^(?:[\w.-]+/){0,4}[\w.-]+\.(?:php\d?|s?html?|aspx?|jsp|cgi|pl)$', re.I)
SENSITIVE = re.compile(
    r'(?i)(?:^|[/._-])(?:secrets?|tokens?|privkey|private|credentials?|passwd|passwords?|auth|'
    r'htpasswd|htaccess|ssl|acme|certs?|certificates?|id_rsa|keys?|keytab|pem|pfx|p12|crt|'
    r'uploads?|cookies?|sessions?|backups?|logs?|ssh|env)(?:$|[/._-])'
)
# No interpolation or traversals are allowed in a projected host path.
def safe_path(value):
    if not isinstance(value, str) or not 1 < len(value) <= 430:
        return ''
    value = value.rstrip('/')
    if not re.fullmatch(r'(?:/[\w][\w .+-]{0,135})+', value) or SENSITIVE.search(value):
        return ''
    if any(value == p or value.startswith(p + '/') for p in ('/dev', '/proc', '/sys', '/run')):
        return ''
    return value


def site_name(value):
    if not isinstance(value, str):
        return ''
    for name in value.split():
        if (WORD.fullmatch(name) and name not in ('_', 'localhost', 'default', '*')
                and not re.fullmatch(r'[\d.]+', name) and not SENSITIVE.search(name)):
            return name
    return ''


def join(parts):
    return ' · '.join(dict.fromkeys(part for part in parts if part))


@dataclass
class Block:
    """A server block and its nested directives needed for entry verification."""
    name: str = ''
    root: str = ''
    index: list = field(default_factory=list)
    ports: set = field(default_factory=set)
    web_ports: set = field(default_factory=set)
    tls_ports: set = field(default_factory=set)
    tls: bool = False
    scoped: dict = field(default_factory=dict)
    passes: list = field(default_factory=list)
    aliases: list = field(default_factory=list)
    php: str = ''
    fallback: bool = False
    dynamic: bool = False

    def listen(self, value, bare=True, tls=False):
        # Only literal endpoints in the current virtual host, never upstream targets.
        prefix = r'(?:(?:[A-Za-z0-9.*_-]+|\[[a-fA-F0-9:]+\]):)'
        m = re.fullmatch(prefix + ('?' if bare else '') + r'([0-9]{1,5})', value)
        if m and 0 < int(m[1]) <= 65535:
            port = int(m[1])
            self.ports.add(port)
            if tls or port in (443, 8443):
                self.tls_ports.add(port)
            if not value.lower().startswith(('127.', 'localhost:', '[::1]:')):
                self.web_ports.add(port)

    def set_root(self, location, value):
        path = safe_path(value)
        if not path:
            self.dynamic = self.dynamic or '$' in value
        elif not location:
            self.root = path
        elif path not in ('/tmp', '/var/tmp'):
            self.scoped.setdefault(location, path)

    def roots(self):
        # More-specific locations may serve ancillary assets. Do not promote their
        # directories to independent sites when a default document root exists.
        primary = self.scoped.get('/') or self.root
        if primary:
            return [primary]
        return list(dict.fromkeys(self.scoped.values()))[:4] or ['']


def nginx_tokens(text):
    """Split directives, omitting comments, quoted delimiters and variable braces."""
    args, word, quote = [], [], ''
    escaped = comment = variable = False
    for char in text:
        if comment:
            if char == '\n':
                comment = False
            continue
        if escaped:
            word.append(char)
            escaped = False
        elif char == '\\':
            escaped = True
        elif quote:
            if char == quote:
                quote = ''
            else:
                word.append(char)
        elif char in ("'", '"'):
            quote = char
        elif char == '#':
            comment = True
        elif char in '{};' or char.isspace():
            if char == '{' and word and word[-1] == '$':
                variable = True
                word.append(char)
                continue
            if char == '}' and variable:
                variable = False
                word.append(char)
                continue
            if word and len(args) < 50:
                args.append(''.join(word))
            word = []
            variable = False
            if char in '{};':
                yield args, char
                args = []
        else:
            word.append(char)


def nginx(text):
    blocks, stack, upstream = [], [], {}
    current = None
    inherited = Block()
    for args, end in nginx_tokens(text):
        key = args[0].lower() if args else ''
        if end == '{':
            if len(stack) >= 72 or len(blocks) >= MAX_SITES:
                break
            if key == 'server' and len(args) == 1 and not current and (not stack or stack[-1][0] == 'http'):
                current = Block(root=inherited.root, index=inherited.index[:])
                blocks.append(current)
            elif key == 'upstream' and len(args) == 2 and WORD.fullmatch(args[1]):
                upstream[args[1]] = 0
            stack.append((key, args[-1] if len(args) > 1 else ''))
            continue
        if end == '}':
            if stack and stack.pop()[0] == 'server':
                current = None
            continue
        if len(args) < 2:
            continue
        if stack and stack[-1][0] == 'upstream' and key == 'server':
            name = stack[-1][1]
            if name in upstream:
                upstream[name] += 1
            continue
        if not current:
            if stack and stack[-1][0] == 'http':
                if key == 'root':
                    inherited.set_root('', args[1])
                elif key == 'index':
                    inherited.index = args[1:]
            continue
        location = next((value for kind, value in reversed(stack) if kind == 'location'), '')
        if key == 'listen' and stack and stack[-1][0] == 'server':
            current.listen(args[1], tls='ssl' in args[2:])
        elif key == 'ssl' and args[1].lower() == 'on':
            current.tls = True
        elif key == 'root':
            current.set_root(location, args[1])
        elif key == 'server_name':
            current.name = site_name(' '.join(args[1:]))
        elif key == 'index' and (not location or location == '/'):
            current.index = args[1:]
        elif key == 'alias' and safe_path(args[1]):
            current.aliases.append(safe_path(args[1]))
        elif key == 'include':
            match = re.fullmatch(r'enable-php(?:-(\d{2,3}))?\.conf', pp.basename(args[1]), re.I)
            if match:
                version = match[1]
                current.php = 'PHP ' + version[0] + '.' + version[1:] if version else 'PHP'
        elif key == 'try_files' and '/index.html' in args:
            current.fallback = True
        elif key in ('proxy_pass', 'fastcgi_pass', 'uwsgi_pass', 'grpc_pass', 'scgi_pass'):
            # Store only the dispatch type and a possible upstream block name.
            name = re.fullmatch(r'(?:(?:https?|grpcs?)://)?([\w.-]+)(?:/[^?]*)?', args[1])
            current.passes.append((key, name[1] if name else ''))
    return blocks, upstream


def apache(text):
    """Read VirtualHost blocks separately, respecting server-wide defaults."""
    blocks = []
    default = Block()
    current = default
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith('#'):
            continue
        if re.match(r'(?i)^<VirtualHost(?:\s|>)', line):
            if len(blocks) >= MAX_SITES:
                break
            current = Block(root=default.root, index=default.index[:])
            for address in line.split('>', 1)[0].split()[1:]:
                current.listen(address, bare=False)
            blocks.append(current)
            continue
        if re.match(r'(?i)^</VirtualHost\s*>', line):
            current = default
            continue
        fields = line.split(None, 1)
        if len(fields) != 2:
            continue
        key = fields[0].lower()
        value = fields[1].strip().strip('"\x27')
        if key == 'servername':
            current.name = site_name(value.split(':', 1)[0])
        elif key == 'documentroot':
            current.set_root('', value)
        elif key == 'directoryindex':
            current.index = [s.strip('"\x27') for s in fields[1].split()]
        elif key == 'sslengine' and value.lower() == 'on':
            current.tls = True
        elif key in ('proxypass', 'proxypassmatch') and not value.endswith(' !'):
            current.passes.append(('fastcgi_pass' if 'fcgi://' in value.lower() else 'proxy_pass', ''))
        elif key == 'sethandler' and 'fcgi://' in value.lower():
            current.passes.append(('fastcgi_pass', ''))
        elif key == 'alias':
            target = safe_path(value.split(None, 1)[-1].strip('"\x27'))
            if target:
                current.aliases.append(target)
    if not blocks and (default.root or default.passes or default.dynamic):
        blocks.append(default)
    return blocks, {}


def project(value, mounts):
    if not mounts:
        return value
    for dest in sorted(mounts, key=len, reverse=True):
        if value == dest or value.startswith(dest + '/'):
            return safe_path(mounts[dest] + value[len(dest):])
    return ''


class Inspector:
    def __init__(self, tree, report, label):
        self.t = tree
        self.report = report
        self.label = str(label)
        self.results = []
        self.seen = set()
        self.total = self.count = 0

    def warn(self, message):
        warnings = self.report.setdefault('warnings', [])
        if len(warnings) < 35 and message not in warnings:
            warnings.append(message)

    def visible(self, path, directory=False):
        try:
            return self.t.isdir(path) if directory else self.t.exists(path)
        except OSError:
            self.warn('部分目录或文件不可见，请核对当前会话的读取权限。')
            return False

    def entries(self, folder, directories=False):
        if not self.visible(folder, True):
            return
        try:
            values = self.t.dirs(folder) if directories else self.t.files(folder)
            yield from islice(values, 120 if directories else MAX_CONFIGS)
        except OSError:
            self.warn('部分目录无法列举，仅显示当前会话可见的站点。')

    def read(self, path):
        if self.count >= MAX_CONFIGS or self.total >= MAX_BYTES:
            self.warn('站点配置检查达到读取上限，仅显示已核对的记录。')
            return ''
        if not safe_path(path) or not self.visible(path) or self.visible(path, True):
            return ''
        self.count += 1
        try:
            size = self.t.size(path)
            if not 0 < size <= CONFIG_LIMIT:
                if size:
                    self.warn('部分站点配置超过单文件读取上限，已跳过。')
                return ''
            if self.total + size > MAX_BYTES:
                self.warn('站点配置检查达到读取上限，仅显示已核对的记录。')
                return ''
            self.total += size
            return self.t.text(path, size)
        except (OSError, ValueError, RuntimeError, KeyError):
            self.warn('部分站点配置不可读，结果仅包含当前会话可见的项目。')
            return ''

    def configs(self, folder):
        for path in self.entries(folder):
            name = pp.basename(path)
            if not safe_path(path) or not WORD.fullmatch(name):
                continue
            if name in ('phpfpm_status.conf', 'nginx-status.conf', 'gitlab-health.conf'):
                continue
            if name.endswith('.conf') or ('/sites-' in folder and not name.endswith(('.bak', '.old', '.disabled', '.orig'))):
                yield path

    def mounts(self, directory):
        """Use Docker host-side metadata. Do not inspect env, images or commands."""
        path = directory + '/hostconfig.json'
        if not self.visible(path):
            path = directory + '/config.v2.json'
        raw = self.read(path)
        if not raw:
            return path, {}
        try:
            metadata = json.loads(raw)
        except (ValueError, RecursionError):
            self.warn('部分 Docker 挂载记录无法解析，已跳过。')
            return path, {}
        pairs = {}
        if not isinstance(metadata, dict):
            return path, {}
        binds = metadata.get('Binds')
        if isinstance(binds, list):
            for bind in binds[:150]:
                parts = bind.split(':') if isinstance(bind, str) else []
                if len(parts) >= 2:
                    pairs[parts[1]] = parts[0]
        entries = metadata.get('MountPoints')
        if isinstance(entries, dict):
            for dest, values in islice(entries.items(), 150):
                if isinstance(values, dict):
                    pairs[dest] = values.get('Source')
        specs = metadata.get('Mounts')
        if isinstance(specs, list):
            for spec in specs[:150]:
                if isinstance(spec, dict) and spec.get('Type') == 'bind' and isinstance(spec.get('Target'), str):
                    pairs[spec['Target']] = spec.get('Source')
        return path, {safe_path(dest): safe_path(source) for dest, source in pairs.items()
                      if safe_path(dest) and safe_path(source) and not safe_path(source).startswith('/etc/ssh')}

    def docker(self):
        for folder in ('/var/lib/docker/containers', '/docker/containers', '/containers'):
            for sub in self.entries(folder, True):
                if not safe_path(sub):
                    continue
                path, mounts = self.mounts(sub)
                if not mounts:
                    continue
                roots = {'/usr/share/nginx/html': 'Nginx', '/var/www/html': '', '/var/www': '',
                         '/usr/local/apache2/htdocs': 'Apache', '/app/public': ''}
                by_server = defaultdict(list)
                for dest, source in mounts.items():
                    if dest.startswith('/etc/nginx/') or dest == '/etc/nginx':
                        product = 'Nginx'
                    elif dest.startswith(('/etc/apache2/', '/etc/httpd/', '/usr/local/apache2/conf/')):
                        product = 'Apache'
                    else:
                        continue
                    if dest.endswith('.conf') and source.endswith('.conf'):
                        by_server[product].append(source)
                    elif pp.basename(dest) in ('conf.d', 'sites-enabled', 'sites-available'):
                        by_server[product].extend(self.configs(source))
                    elif dest == '/etc/nginx':
                        by_server[product].append(pp.join(source, 'nginx.conf'))
                        by_server[product].extend(self.configs(pp.join(source, 'conf.d')))
                observed = set()
                for server, files in by_server.items():
                    observed.update(self.scan('Docker · ' + server, files, mounts))
                for dest, server in roots.items():
                    if dest not in mounts or dest in observed:
                        continue
                    if any(r.startswith(dest + '/') for r in observed):
                        continue
                    self.add('Docker' + (' · ' + server if server else ''), path,
                             Block(root=dest), dest, mounts, {})

    def scan(self, server, files, mounts=None):
        observed = set()
        blocks = []
        upstream = {}
        for path in dict.fromkeys(files):
            text = self.read(path)
            if not text:
                continue
            parsed, groups = apache(text) if 'Apache' in server else nginx(text)
            upstream.update(groups)
            for block in parsed:
                blocks.append((path, block))
        for path, block in blocks:
            for root in block.roots():
                if not root and not block.dynamic and not block.passes:
                    continue
                observed.add(root)
                self.add(server, path, block, root, mounts, upstream)
        return observed

    def framework(self, root, entry):
        if '/gitlab-rails/public' in root:
            result = ['GitLab', 'Ruby on Rails']
            for child, name in (('postgresql/data', 'PostgreSQL'), ('redis', 'Redis'), ('gitaly', 'Gitaly')):
                if self.visible('/var/opt/gitlab/' + child, True):
                    result.append(name + ' 目录')
            return result
        if not entry.lower().endswith(('.php', '.php5', '.php7', '.php8')):
            return []
        project_root = pp.dirname(root) if pp.basename(root) == 'public' else root
        if self.visible(pp.join(project_root, 'thinkphp/base.php')):
            return ['ThinkPHP']
        if self.visible(pp.join(project_root, 'artisan')) and self.visible(pp.join(project_root, 'bootstrap'), True):
            return ['Laravel']
        if self.visible(pp.join(root, 'wp-includes'), True) and self.visible(pp.join(root, 'wp-content'), True):
            return ['WordPress']
        return []

    def add(self, server, path, block, configured, mounts, groups):
        if len(self.results) >= MAX_SITES:
            self.warn('站点记录已达到显示上限。')
            return
        root = project(configured, mounts) if configured else ''
        if root and root.startswith(('/etc/', '/var/lib/docker/containers/')):
            root = ''
        basis = []
        advice = []
        deps = []
        entry = ''
        if mounts and configured:
            if root:
                basis.append('挂载 ' + configured + ' → ' + root)
            else:
                basis.append('容器目录 ' + configured)
        if '/sites-available/' in path:
            basis.append('候选配置，启用情况未确认')
        if block.fallback:
            basis.append('try_files 回退到 index.html')
        methods = {'proxy_pass': '反向代理', 'fastcgi_pass': 'FastCGI', 'uwsgi_pass': 'uWSGI',
                   'grpc_pass': 'gRPC', 'scgi_pass': 'SCGI'}
        for mode, target in block.passes:
            deps.append(methods[mode])
            if target and target in groups:
                count = groups[target]
                if target == 'gitlab-workhorse':
                    deps.append('GitLab Workhorse')
                if count:
                    basis.append('代理引用 upstream 组，配置了 ' + str(count) + ' 个后端条目')
                else:
                    basis.append('代理引用 upstream 组')
            else:
                basis.append('配置含 ' + mode if 'Nginx' in server else '配置含 ' + methods[mode] + ' 指令')
        if block.aliases:
            targets = {project(a, mounts) for a in block.aliases[:16]}
            hidden = sum(not target or not self.visible(target, True) for target in targets)
            basis.append('alias 映射 ' + str(len(targets)) + ' 处')
            if hidden:
                advice.append('有 ' + str(hidden) + ' 个别名目录未确认，请核对挂载和读取权限。')
        if root:
            candidates = block.index or ['index.html', 'index.htm', 'index.php', 'index.nginx-debian.html']
            if self.visible(root, True):
                for item in candidates[:18]:
                    if not RELATIVE.fullmatch(item) or not safe_path('/' + item):
                        continue
                    candidate = pp.join(root, item)
                    if self.visible(candidate) and not self.visible(candidate, True):
                        entry = candidate
                        break
                if entry:
                    status = '入口可见'
                    basis.append('入口按 ' + ('index' if 'Nginx' in server else 'DirectoryIndex') + ' 顺序核对'
                                 if block.index else '常见入口文件')
                elif block.passes:
                    status = '代理配置'
                    advice.append('根目录可见，主请求可能由后端处理，请核对默认路由和代理配置。')
                else:
                    status = '入口待核对'
                    advice.append('目录可见，未确认默认入口，请核对入口名称、发布目录和读取权限。')
                deps.extend(self.framework(root, entry))
            else:
                status = '目录未确认'
                advice.append('当前会话未见站点目录，请核对路径、软链接、挂载和读取权限。')
        elif configured or block.dynamic:
            status = '目录未确认'
            advice.append('请核对容器内的实际目录与挂载映射。' if mounts else '请核对变量展开后的绝对路径。')
        else:
            status = '代理配置'
        if block.php or entry.lower().endswith('.php'):
            deps.append(block.php or 'PHP')
            if block.php:
                basis.append('配置引用 PHP 处理器')
            advice.append('核对 PHP 版本、处理器配置和项目依赖。')
        if block.passes:
            advice.append('核对代理规则及后端服务配置，未访问任何目标地址。')
        if not advice:
            advice.append('可复核入口顺序和静态资源发布路径。')
        if '/gitlab-rails/public' in root:
            name = 'GitLab'
        elif mounts and configured:
            name = (pp.basename(pp.dirname(root)) if pp.basename(root) in ('html', 'data', 'public')
                    else pp.basename(root)) or block.name
        else:
            name = block.name
        name = name or pp.basename(path).removesuffix('.conf') or pp.basename(root)
        ports = '、'.join(map(str, sorted(block.ports)[:24]))
        key = (server, name, root, configured, ports)
        if key in self.seen:
            return
        self.seen.add(key)
        # Keep the protocol alongside each non-loopback configured port, without
        # exposing a fallback URL, arbitrary server_name or upstream addresses.
        web_ports = ' '.join(('https' if block.tls or port in block.tls_ports else 'http') + '/' + str(port)
                             for port in sorted(block.web_ports)[:24])
        self.results.append(dict(name=name, server=server, status=status, root=root, entry=entry, ports=ports,
                                 path=path, webPorts=web_ports, dependency=join(deps) or ('静态入口' if entry else ''),
                                 relation=join(basis), advice=''.join(advice), volume=self.label))

    def run(self):
        for product, base, names, folders in SERVICES:
            if not self.visible(base, True):
                continue
            files = [pp.join(base, p) for p in names]
            for folder in folders:
                files.extend(self.configs(pp.join(base, folder) if folder else base))
            self.scan(product, files)
        self.docker()
        products = defaultdict(set)
        for row in self.results:
            if row['root']:
                products[row['root']].add(row['server'])
        for row in self.results:
            other = sorted(products[row['root']] - {row['server']})
            if other:
                row['relation'] = join([row['relation'], '另一份 ' + '、'.join(other) + ' 配置指向同一目录'])
                row['advice'] += '请核对实际启用的服务。'
        self.results.sort(key=lambda row: (
            row['name'] in ('0.default', 'default', 'nginx', 'phpmyadmin'),
            row['status'] == '目录未确认', row['name']))
        return self.results


def inspect_sites(tree, report, label):
    """Return JSON-safe string fields for visible server configuration records.

    name, server, status, root, entry, path, dependency, relation, advice, volume.
    Paths refer to the current server, never to a remote backend. No raw
    configuration directives, credentials or upstream addresses are returned.
    """
    return Inspector(tree, report, label).run()

