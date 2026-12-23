"""Build a bounded, script-free, in-memory view of a known SSH site's HTML.

The HTTP handler never receives an SFTP channel or a filesystem path. Its
entire namespace is an unguessable prefix and a frozen set of resource IDs.
"""
import html
import http.client
import ipaddress
import posixpath as pp
import re
import secrets
import stat
import threading
import time
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

from site_inspect import safe_path

MIB = 1024 * 1024
MAX_FILES = 96
MAX_TOTAL = 16 * MIB
MAX_DOCUMENT = 512 * 1024
IDLE_SECONDS = 15 * 60
HTML = {'.htm', '.html'}
IMAGES = {'.png': ('image/png', b'\x89PNG\r\n\x1a\n'), '.jpg': ('image/jpeg', b'\xff\xd8\xff'),
          '.jpeg': ('image/jpeg', b'\xff\xd8\xff'), '.gif': ('image/gif', b'GIF8'),
          '.webp': ('image/webp', b'RIFF'), '.ico': ('image/x-icon', b'\x00\x00\x01\x00')}
FONTS = {'.woff': ('font/woff', b'wOFF'), '.woff2': ('font/woff2', b'wOF2')}
MEDIA = {**IMAGES, **FONTS}
TYPES = HTML | {'.css'} | MEDIA.keys()
PRIVATE = re.compile(r'(?i)(?:^|[/._-])(?:config(?:uration)?s?|database|mysql|postgres(?:ql)?|'
                     r'passwd|shadow|\.git|bak|dumps?|password|sql|cgi|php\d?|jsp|aspx?|'
                     r'conf|adminer|phpmyadmin|web-inf|node_modules|vendor|cache|\.svn)(?:$|[/._-])')
PUBLIC = re.compile(r'^/(?:var/www(?:/|$)|www/(?:wwwroot|sites)/|www/server/nginx/html(?:/|$)|usr/share/nginx/html(?:/|$)|'
                    r'usr/local/(?:apache2/htdocs|nginx/html|tomcat/webapps)(?:/|$)|'
                    r'(?:srv|opt|data|apps?|projects?)/|home/[\w.-]+/[\w.-]+)')
SOURCE = re.compile(r'<\?(?!xml\b)|<%|<!--#|-----BEGIN [A-Z ]*PRIVATE KEY-----', re.I)
CSS_URL = re.compile(r'''url\(\s*["']?([^"')\r\n]{1,1024})["']?\s*\)''', re.I)
CSS_IMPORT = re.compile(r'''@import\s+["']([^"'\r\n]{1,1024})["']''', re.I)


class PreviewError(Exception):
    """Fixed user-facing messages only."""


def suitable(root, entry):
    return bool(root and entry and safe_path(root) == root and PUBLIC.match(root)
                and safe_path(entry) == entry and entry.startswith(root + '/')
                and not PRIVATE.search(entry) and pp.splitext(entry)[1].lower() in HTML
                and len(entry.split('/')) <= 22)


def web_urls(site, report):
    """Unverified candidates from configuration only. Never address upstreams."""
    try:
        peer = ipaddress.ip_address(report['sshPeer']['host'])
    except (KeyError, TypeError, ValueError):
        return []
    if peer.is_multicast or peer.is_unspecified or '%' in str(peer):
        return []
    host = f'[{peer}]' if peer.version == 6 else str(peer)
    ports = {int(port): scheme for scheme, port in
             re.findall(r'\b(https?)/([0-9]{1,5})\b', site.get('webPorts', ''))
             if 0 < int(port) <= 65535}
    if 'Docker' in site.get('server', ''):
        # A container port alone is not a host endpoint. Match the actual
        # bind(s) associated with this site's configuration or document root.
        mapped = {}
        for c in report.get('containers', []):
            mounts = [m.split(' → ', 1)[0] for m in c.get('mounts', [])]
            if not (site.get('path') in (c.get('hostPath'), c.get('path')) or
                    any(src.startswith('/') and any(p == src or p.startswith(src + '/')
                        for p in (site.get('path', ''), site.get('root', ''))) for src in mounts)):
                continue
            if c.get('network') == 'host':
                mapped.update(ports)
                continue
            for mapping in c.get('ports', []):
                m = re.fullmatch(r'(?:(.+):)?([0-9]{1,5}) → ([0-9]{1,5})/tcp', mapping)
                if not m or (m[1] and m[1] != host) or not 0 < int(m[2]) <= 65535:
                    continue
                scheme = ports.get(int(m[3]))
                if not site.get('ports') and any(s in site['server'] for s in ('Nginx', 'Apache')):
                    scheme = {80: 'http', 443: 'https'}.get(int(m[3]))
                if scheme:
                    mapped[int(m[2])] = scheme
        ports = mapped
    urls = []
    for port, scheme in sorted(ports.items())[:12]:
        if port == report['sshPeer'].get('port'):
            continue
        suffix = '' if (scheme, port) in (('http', 80), ('https', 443)) else ':' + str(port)
        urls.append(f'{scheme}://{host}{suffix}/')
    return urls


def catalog(report):
    """Bind UI indices to server-side paths from this report only."""
    targets = {}
    for i, site in enumerate(report.get('sites', [])):
        root, entry = site.get('root', ''), site.get('entry', '')
        site['webUrls'] = web_urls(site, report)
        site['staticPreview'] = suitable(root, entry)
        if site['staticPreview']:
            targets[i] = (root, entry)
    return targets


def read_file(sftp, path, limit):
    """Revalidate each component on every read; reject aliases and special files."""
    current = ''
    for part in path[1:].split('/'):
        current += '/' + part
        attrs = sftp.lstat(current)
        if current != path and not stat.S_ISDIR(attrs.st_mode or 0):
            raise PermissionError()
    if (not stat.S_ISREG(attrs.st_mode or 0) or type(attrs.st_size) != int
            or not 0 < attrs.st_size <= limit or sftp.normalize(path) != path):
        raise PermissionError()
    with sftp.open(path, 'rb') as stream:
        if sftp.normalize(path) != path:
            raise PermissionError()
        raw = stream.read(attrs.st_size)
    if len(raw) != attrs.st_size:
        raise OSError()
    return raw


def decode(raw):
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = raw.decode('gb18030', 'replace')
    if '\x00' in text or SOURCE.search(text):
        raise ValueError()
    return text


def css(value, link):
    # Inline closing markup cannot leave a style element. Browser CSP also
    # confines escaped CSS references to the snapshot's loopback origin.
    def rewrite(match):
        return 'url("' + (link(match[1], MEDIA.keys() | {'.css'}) or 'about:blank') + '")'
    value = CSS_URL.sub(rewrite, value.replace('<', r'\3c '))
    return CSS_IMPORT.sub(lambda m: '@import ' + rewrite(m), value)


class Document(HTMLParser):
    """Rebuild presentation markup; no scripts, forms, frames or refresh tags."""
    allowed = frozenset('html head body title style link header footer nav main article section aside div span '
                        'p b i em strong small mark abbr address blockquote br hr h1 h2 h3 h4 h5 h6 pre code '
                        'table tbody thead tfoot td th tr caption col colgroup a img figure figcaption '
                        'ol ul li dl dt dd s u sub sup time label details summary button noscript'.split())
    attributes = frozenset('class id title width height alt lang dir rowspan colspan type role aria-label'.split())

    def __init__(self, link):
        super().__init__(convert_charrefs=True)
        self.link = link
        self.out = ['<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">']
        self.mode = ''
        self.visible = False

    def handle_starttag(self, tag, pairs):
        if tag in ('script', 'style', 'title'):
            self.mode = tag
        if tag not in self.allowed or tag == 'noscript':
            return
        attrs = {key: val for key, val in pairs if val is not None}
        clean = {key: val for key, val in attrs.items() if key in self.attributes}
        if 'style' in attrs:
            clean['style'] = css(attrs['style'], self.link)
        if tag == 'img':
            src = self.link(attrs.get('src', ''), IMAGES)
            if src:
                clean['src'] = src
                self.visible = True
        elif tag == 'link':
            if 'stylesheet' not in attrs.get('rel', '').lower().split():
                return
            dest = self.link(attrs.get('href', ''), {'.css'})
            if not dest:
                return
            clean.update(rel='stylesheet', href=dest)
        elif tag == 'a':
            dest = self.link(attrs.get('href', ''), HTML)
            if dest:
                clean['href'] = dest
        fields = ''.join(' ' + k + '="' + html.escape(v, quote=True) + '"' for k, v in clean.items())
        self.out.append('<' + tag + fields + '>')

    def handle_endtag(self, tag):
        if self.mode == tag:
            self.mode = ''
        if tag in self.allowed and tag not in ('noscript', 'br', 'hr', 'img', 'link', 'col'):
            self.out.append('</' + tag + '>')

    def handle_data(self, data):
        if self.mode == 'script':
            return
        if self.mode == 'style':
            self.out.append(css(data, self.link))
        else:
            if not self.mode and data.strip():
                self.visible = True
            self.out.append(html.escape(data, quote=False))


class Snapshot:
    def __init__(self, sftp, target, stop):
        self.root, entry = target
        if not suitable(self.root, entry):
            raise PreviewError('没有可预览的静态入口。请核对公开目录和 HTML 文件。')
        self.prefix = '/' + secrets.token_hex(16) + '/'
        self.queue = [entry]
        self.alias = {entry: self.prefix}
        self.files = {}
        self.skipped = 0
        self.pages = 1
        left = MAX_TOTAL
        end = time.monotonic() + 24
        # A single read-only SFTP channel builds all content before serving.
        # Additional requests never cause further SSH operations.
        sftp.get_channel().settimeout(8)
        for i, path in enumerate(self.queue):
            if stop.is_set():
                raise PreviewError('预览已停止。')
            if time.monotonic() > end or left <= 0:
                self.skipped += len(self.queue) - i
                break
            ext = pp.splitext(path)[1].lower()
            limit = MAX_DOCUMENT if ext in HTML else MIB if ext == '.css' else 4 * MIB
            try:
                raw = read_file(sftp, path, min(limit, left))
                left -= len(raw)
                def link(ref, types):
                    return self.reference(path, ref, types)
                if ext in HTML:
                    page = Document(link)
                    page.feed(decode(raw))
                    page.close()
                    if not page.visible and i == 0:
                        raise PreviewError('未找到可静态展示的正文。页面可能依赖脚本或后端，请核对原站入口。')
                    body = ''.join(page.out).encode('utf-8')
                    mime = 'text/html; charset=utf-8'
                elif ext == '.css':
                    body = css(decode(raw), link).encode('utf-8')
                    mime = 'text/css; charset=utf-8'
                else:
                    mime, signature = MEDIA[ext]
                    if not raw.startswith(signature) or (ext == '.webp' and raw[8:12] != b'WEBP'):
                        raise ValueError()
                    body = raw
                self.files[self.alias[path]] = (mime, body)
            except (OSError, ValueError, AssertionError, UnicodeError):
                if i == 0:
                    raise PreviewError('入口不可读取或包含动态源码。请检查路径、软链接、权限及 512 KiB 的入口限制。') from None
                self.skipped += 1
        if self.prefix not in self.files:
            raise PreviewError('未取得静态首页，预览没有启动。')

    def reference(self, base, ref, types):
        if not ref or len(ref) > 1024 or ref.startswith(('//', '#')):
            return ''
        try:
            parsed = urlsplit(ref)
            path = unquote(parsed.path, errors='strict')
        except (ValueError, UnicodeError):
            return ''
        if not path or parsed.scheme or parsed.netloc or path.startswith('//') or '\\' in path:
            return ''
        if path == '/':
            return self.prefix if HTML == types else ''
        if path.endswith('/'):
            path += 'index.html'
        local = pp.normpath(pp.join(self.root if path.startswith('/') else pp.dirname(base), path.lstrip('/')))
        ext = pp.splitext(local)[1].lower()
        if (not local.startswith(self.root + '/') or safe_path(local) != local or PRIVATE.search(local)
                or len(local.split('/')) > 22 or ext not in TYPES or ext not in types):
            return ''
        if local not in self.alias:
            if len(self.queue) >= MAX_FILES or (ext in HTML and self.pages >= 8):
                self.skipped += 1
                return ''
            if ext in HTML:
                self.pages += 1
            self.alias[local] = self.prefix + str(len(self.queue))
            self.queue.append(local)
        return self.alias[local]


class Handler(BaseHTTPRequestHandler):
    server_version = 'XYZ-SSH'
    sys_version = ''
    timeout = 3

    def log_message(self, *args):
        pass

    def send_error(self, code, *args, **kwargs):
        self.send_response(code)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def do_GET(self):
        server = self.server
        if (server.stopped.is_set() or self.headers.get_all('Host') != [server.address]
                or self.headers.get('Sec-Fetch-Site', 'none') not in ('none', 'same-origin')
                or self.headers.get('Origin', server.origin) != server.origin
                or self.path not in server.snapshot.files):
            self.send_error(404)
            return
        mime, body = server.snapshot.files[self.path]
        server.last = time.monotonic()
        self.send_response(200)
        self.send_header('Content-Security-Policy', "sandbox allow-same-origin; default-src 'none'; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self'; font-src 'self'; "
                         "form-action 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('X-DNS-Prefetch-Control', 'off')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    do_HEAD = do_GET


class Preview(ThreadingHTTPServer):
    """One loopback listener per user-selected snapshot, stopped on disconnect."""
    allow_reuse_address = False
    request_queue_size = 12

    def __init__(self, snapshot, on_expire):
        super().__init__(('127.0.0.1', 0), Handler)
        self.snapshot = snapshot
        self.address = '127.0.0.1:' + str(self.server_port)
        self.origin = 'http://' + self.address
        self.url = self.origin + snapshot.prefix
        self.last = time.monotonic()
        self.stopped = threading.Event()
        self.slots = threading.BoundedSemaphore(12)
        self.on_expire = on_expire
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        # Verify the listener and exact document via HTTP before advertising it.
        client = http.client.HTTPConnection('127.0.0.1', self.server_port, timeout=3)
        try:
            client.request('GET', snapshot.prefix)
            response = client.getresponse()
            if response.status != 200 or response.read() != snapshot.files[snapshot.prefix][1]:
                raise PreviewError('本机未能验证静态首页。')
        except Exception:
            self.close()
            raise
        finally:
            client.close()

    def process_request(self, request, client_address):
        if self.slots.acquire(blocking=False):
            super().process_request(request, client_address)
        else:
            self.shutdown_request(request)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # Normal browser cancellation should not write diagnostic paths.
        pass

    def run(self):
        self.timeout = .2
        try:
            while not self.stopped.is_set() and time.monotonic() - self.last < IDLE_SECONDS:
                self.handle_request()
        finally:
            self.server_close()
            if not self.stopped.is_set():
                self.stopped.set()
                self.on_expire(self)

    def close(self):
        self.stopped.set()
        self.thread.join(timeout=1)
