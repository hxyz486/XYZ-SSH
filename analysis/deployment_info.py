"""Read-only, bounded deployment facts over the existing SFTP tree.

Only regular files under known configuration paths are read. Executables are
never run. Workbooks, network secrets and log contents are not opened here.
"""
from itertools import islice
from html import unescape
import posixpath as pp
import re

from server_info import SYSTEM, PORTS, SITE, AUDIT, BUSINESS, FILES, add, read_text
from site_inspect import nginx_tokens, safe_path


def _has(report, title):
    return any(row['title'] == title for row in report.get('basicInfo', ()))


def _assignment(text, name):
    m = re.search(r'(?im)^[ \t]*' + name + r'''[ \t]*=[ \t]*['"]?([\w./:+-]{1,96})['"]?[ \t]*(?:#.*)?$''', text)
    return m[1] if m else ''


def _system(t, report):
    for path in ('/usr/bin/env', '/usr/bin/ls', '/bin/ls'):
        if not t.exists(path) or t.isdir(path) or t.limit - t.bytes < 20:
            continue
        header = t.read(path, 20)
        if len(header) != 20 or header[:4] != b'\x7fELF' or header[4] not in (1, 2) or header[5] not in (1, 2):
            continue
        machine = int.from_bytes(header[18:20], 'little' if header[5] == 1 else 'big')
        arch = {(3, 1): 'i386', (62, 2): 'x86_64', (40, 1): 'ARM', (183, 2): 'aarch64',
                (243, 2): 'riscv64', (21, 2): 'ppc64', (22, 2): 's390x'}.get((machine, header[4]))
        if arch:
            add(report, SYSTEM, '系统架构', arch, path, '从系统工具 ELF 头的位数及机器类型判断用户空间架构。', '文件头')
            break
    if not _has(report, '系统时区'):
        path = '/etc/sysconfig/clock'
        zone = _assignment(read_text(t, path, 2048), 'ZONE')
        if re.fullmatch(r'[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+){0,3}', zone):
            add(report, SYSTEM, '系统时区', zone, path, '系统时钟配置中的 ZONE。', '配置')
    path = '/etc/fstab'
    for line in read_text(t, path, 65536).splitlines():
        fields = line.split('#', 1)[0].split()
        if len(fields) >= 3 and fields[1] == '/' and re.fullmatch(r'[a-zA-Z0-9._+-]{2,24}', fields[2]):
            add(report, FILES, '根文件系统', fields[2], path, '挂载点 / 对应的文件系统类型，未检查在线挂载状态。', '配置')
            break
    folder = '/etc/sysconfig/network-scripts'
    if t.isdir(folder):
        names = (p for p in t.files(folder) if re.fullmatch(r'ifcfg-[\w.:-]{1,32}', pp.basename(p)))
        for path in islice(names, 24):
            data = read_text(t, path, 8192)
            dev = _assignment(data, 'DEVICE')
            if dev == 'lo' or not re.fullmatch(r'[\w.:-]{1,32}', dev):
                continue
            proto = _assignment(data, 'BOOTPROTO').lower()
            on = _assignment(data, 'ONBOOT').lower()
            details = [dev]
            if proto in ('dhcp', 'static', 'bootp', 'none'):
                details.append('BOOTPROTO=' + proto)
            if on in ('yes', 'no'):
                details.append('ONBOOT=' + on)
            add(report, SYSTEM, '网络接口', ' · '.join(details), path, '读取接口配置中的 DEVICE、BOOTPROTO 与 ONBOOT。', '配置')


def _rotation(t, report):
    base = '/etc/logrotate.conf'
    config = re.sub(r'(?m)#.*$', '', read_text(t, base, 65536))
    # Apply only directives in effect at the point that logrotate.d is included.
    globals_ = re.sub(r'\{[^{}]*\}', '', config)
    include = re.search(r'(?m)^[ \t]*include[ \t]+/etc/logrotate\.d/?[ \t]*$', globals_)
    defaults = globals_[:include.start()] if include else ''
    for path in ('/etc/logrotate.d/syslog', '/etc/logrotate.d/rsyslog', base):
        text = config if path == base else re.sub(r'(?m)#.*$', '', read_text(t, path, 32768))
        for block in re.finditer(r'([^{}]+)\{([^{}]*)\}', text):
            if not re.search(r'(?<!\S)/var/log/(?:messages|syslog)(?=\s|$)', block[1]):
                continue
            local = re.split(r'(?m)^[ \t]*(?:postrotate|prerotate|firstaction|lastaction)\b', block[2])[0]
            inherited = defaults if path != base else re.sub(r'\{[^{}]*\}', '', config[:block.start(2)])
            section = inherited + '\n' + local
            periods = re.findall(r'(?m)^[ \t]*(hourly|daily|weekly|monthly|yearly|size[ \t]+\d+[kMG]?)(?:[ \t]+\d+)?[ \t]*$', section)
            counts = re.findall(r'(?m)^[ \t]*rotate[ \t]+(\d{1,6})[ \t]*$', section)
            period = periods[-1] if periods else ''
            desc = {'hourly': '每小时', 'daily': '每天', 'weekly': '每周', 'monthly': '每月', 'yearly': '每年'}.get(period, period)
            if counts:
                desc += (' · ' if desc else '') + '保留 ' + counts[-1] + ' 份'
            if desc:
                explanation = '匹配 /var/log/messages 或 /var/log/syslog 的轮转规则。'
                if inherited:
                    explanation += '按 ' + base + ' 中的全局默认值和当前块的覆盖值计算。'
                add(report, AUDIT, 'syslog 日志轮转', desc, path, explanation, '配置')
                return


def _version(t, prefix, php):
    if php:
        candidates = (('/include/php/main/php_version.h', r'#define\s+PHP_VERSION\s+'),
                      ('/bin/php-config', r'version\s*=\s*'))
    else:
        candidates = (('/include/mysql_version.h', r'#define\s+MYSQL_SERVER_VERSION\s+'),
                      ('/include/mysql/mysql_version.h', r'#define\s+MYSQL_SERVER_VERSION\s+'),
                      ('/bin/mysql_config', r'version\s*=\s*'))
    for suffix, key in (*candidates, ('/version.pl', '')):
        path = prefix + suffix
        text = read_text(t, path, 16384)
        m = re.search(r'(?m)^[ \t]*' + key + r'''["']?(\d{1,3}\.\d{1,3}\.\d{1,4}(?:[-+][\w.-]{1,40})?)["']?[ \t]*$''', text)
        if m:
            return m[1], path
    return '', ''


def _packages(t, report):
    php = '/www/server/php'
    roots = ['/usr/local/php']
    if t.isdir(php):
        roots.extend(islice((p for p in t.dirs(php) if re.fullmatch(r'\d{2,3}', pp.basename(p))), 8))
    for prefix in roots:
        binary = prefix + '/bin/php'
        if not t.exists(binary) or t.isdir(binary):
            continue
        version, path = _version(t, prefix, True)
        if version:
            add(report, SITE, 'PHP CLI 版本', version, path,
                '同一安装目录中存在 ' + binary + '。依据版本声明，未执行 PHP 或判断默认命令。', '安装记录')
    for prefix in ('/www/server/mysql', '/usr/local/mysql', '/opt/mysql', '/usr'):
        binary = next((prefix + suffix for suffix in ('/bin/mysqld', '/sbin/mysqld', '/libexec/mysqld')
                       if t.exists(prefix + suffix) and not t.isdir(prefix + suffix)), '')
        if not binary:
            continue
        add(report, BUSINESS, 'MySQL 安装位置', prefix, binary, '按 mysqld 服务程序所在的安装前缀归纳。', '文件位置')
        version, path = _version(t, prefix, False)
        if version:
            add(report, BUSINESS, 'MySQL 版本', version, path, '与 ' + binary + ' 同一安装前缀下的服务端版本声明。', '安装记录')


_SHEET_DIR = re.compile(r'(?:uploads?|files?|downloads?|data|exports?|reports?|excel|[0-9]{2,8}|public|static|storage|报表|导出)', re.I)
_PRIVATE = re.compile(r'pass(?:word|wd)?|secret|key|auth|token|credent|admin|密码|口令|凭据|账号|账户|密钥', re.I)


def _sheets(t, report, root, budget):
    queue = [(root, 0)]
    for folder, depth in queue:
        if not budget[0] or not budget[1] or t.dirs_read + 5 >= t.maxdirs:
            break
        budget[0] -= 1
        for path in t.files(folder):
            name = pp.basename(path)
            if (not name.startswith(('.', '~')) and re.fullmatch(r'[\w .()+-]{1,160}\.xlsx?', name, re.I)
                    and not _PRIVATE.search(name)):
                add(report, FILES, '业务 Excel 文件', path, path, '网站发布目录内的工作簿候选，仅按路径和扩展名识别，未读取表格。', '文件位置')
                budget[1] -= 1
                if not budget[1]:
                    return
        if depth < 3:
            children = (p for p in t.dirs(folder) if _SHEET_DIR.fullmatch(pp.basename(p)))
            queue.extend((p, depth + 1) for p in islice(children, 12))


def _logs(text, root):
    """Select the matching Nginx server block, ignoring location overrides."""
    stack, selected, logs = [], False, []
    for args, delimiter in nginx_tokens(text):
        key = args[0].lower() if args else ''
        if delimiter == '{':
            stack.append(key)
            if key == 'server':
                selected, logs = False, []
        elif delimiter == '}':
            if stack and stack.pop() == 'server' and selected:
                yield from logs
        elif stack and stack[-1] == 'server' and len(args) > 1:
            if key == 'root' and args[1].rstrip('/') == root:
                selected = True
            elif key in ('access_log', 'error_log') and args[1].startswith(('/www/wwwlogs/', '/var/log/', '/usr/local/nginx/logs/')):
                if re.fullmatch(r'/[\w./+-]{1,400}', args[1]) and '..' not in args[1].split('/') and not _PRIVATE.search(args[1]):
                    logs.append((key, args[1]))


def _panel(t, report):
    path = '/www/server/panel/data/session_timeout.pl'
    value = read_text(t, path, 24)
    if re.fullmatch(r'[1-9][0-9]{0,7}', value):
        seconds = int(value)
        display = f'{seconds:,} 秒'
        if seconds % 3600 == 0:
            display += f' · {seconds//3600} 小时'
        add(report, SITE, '宝塔面板超时时间', display, path,
            '面板超时配置文件中的秒数，未测试实际退出行为。','配置')
    for label, binary in [('Nginx','/www/server/nginx/sbin/nginx'), ('Apache','/www/server/apache/bin/httpd'),
                          ('Pure-FTPd','/www/server/pure-ftpd/sbin/pure-ftpd')]:
        if t.exists(binary) and not t.isdir(binary):
            add(report, SITE, label+' 服务程序', binary, binary,
                '安装目录下存在服务程序。站点配置文件可独立留存，不能据此确认服务正在运行。','文件位置')
    path = '/www/server/nginx/src/conf/nginx.conf'
    if t.exists(path) and not t.isdir(path):
        add(report, FILES, 'Nginx 源码目录配置', path, path,
            '位于源码树内，需与运行目录中的主配置区分。','文件位置')
    path = '/www/server/pure-ftpd/etc/pure-ftpd.conf'
    config = read_text(t, path, 65536)
    for match in re.finditer(r'(?im)^[ \t]*Bind[ \t]+[^\s,]+,([1-9]\d{0,4})[ \t]*(?:#.*)?$', config):
        if int(match[1]) <= 65535:
            add(report, PORTS, 'Pure-FTPd', match[1], path, '读取未注释的 Bind 配置，未检查监听状态。', '配置')


def _sites(t, report):
    mains = ('/www/server/nginx/conf/nginx.conf', '/etc/nginx/nginx.conf', '/usr/local/nginx/conf/nginx.conf')
    for path in mains:
        if t.exists(path) and not t.isdir(path):
            add(report, SITE, 'Nginx 主配置', path, path, '已确认标准位置存在主配置文件，未核对进程启动参数。', '文件位置')
    seen, configs, budget = set(), {}, [18, 16]
    for row in report.get('sites', ())[:48]:
        root, path = row.get('root', ''), row.get('path', '')
        if not root or root != safe_path(root) or not path or path != safe_path(path):
            continue
        if pp.basename(root).lower() == 'phpmyadmin':
            ports = row.get('ports')
            if ports and not any(x['group'] == PORTS and x['path'] == path and x['value'] == ports for x in report.get('basicInfo', ())):
                add(report, PORTS, 'phpMyAdmin', ports, path, '网站根目录对应 phpMyAdmin 的虚拟主机配置端口。', '配置')
            continue
        if not root.startswith(('/www/wwwroot/', '/var/www/', '/srv/', '/www/sites/', '/usr/share/nginx/html/')):
            continue
        if 'Nginx' in row.get('server', '') and 'Docker' not in row['server']:
            if path not in mains:
                add(report, SITE, 'Nginx 虚拟主机配置', path, path, '站点配置声明的根目录为 ' + root + '。', '配置')
            if path not in configs and len(configs) < 12:
                configs[path] = read_text(t, path, 65536)
            for key, log in _logs(configs.get(path, ''), root):
                title = '站点访问日志' if key == 'access_log' else '站点错误日志'
                add(report, AUDIT, title, log, path, '站点 ' + root + ' 的 server 级 ' + key + ' 声明。',
                    '文件可见' if t.exists(log) and not t.isdir(log) else '配置')
        if root not in seen and t.isdir(root):
            seen.add(root)
            add(report, SITE, '站点目录', root, path, '网站配置指定的根目录可见。', '目录可见')
            entry = row.get('entry', '')
            if entry in (root+'/index.html', root+'/index.htm') and t.exists(entry) and not t.isdir(entry):
                title = re.search(r'(?is)<title\s*>([^<>\x00]{1,120})</title\s*>', t.text(entry,16384))
                if title:
                    text = ' '.join(unescape(title[1]).split())
                    if not _PRIVATE.search(text):
                        add(report, SITE, '静态首页标题', text, entry, '从首页前 16 KiB 的 title 标签读取，未执行页面脚本。', '页面声明')
            if t.exists(root+'/login.php') and not t.isdir(root+'/login.php'):
                add(report, FILES, '站点文件 login.php', root+'/login.php', root+'/login.php',
                    '站点根目录存在同名文件，仅核对路径。', '文件位置')
            _sheets(t, report, root, budget)


def collect(tree, report):
    """Append evidence-backed fields after system_info and service_info."""
    if tree.scope != '/':
        return
    for fn in (_system, _rotation, _packages, _panel, _sites):
        try:
            fn(tree, report)
        except (OSError, ValueError, UnicodeError):
            continue
