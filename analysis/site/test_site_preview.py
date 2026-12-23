"""Synthetic static sites only. No login, remote listener or host commands."""
import http.client
import io
import stat
import sys
import threading
import time
import unittest
from contextlib import nullcontext
from pathlib import Path
from queue import Queue
from types import SimpleNamespace
from unittest.mock import patch

from site_preview import Preview, PreviewError, Snapshot, catalog, suitable

ROOT = '/var/www/示例/public'
HOME = ROOT + '/pages/home.htm'
DATA = {
    HOME: '''<!doctype html><html><head><title>示例</title>
        <meta http-equiv="refresh" content="0;url=https://invalid.example/">
        <base href="https://invalid.example/"><link rel="stylesheet" href="/main.css?v=1">
        <script>document.title="BAD"</script></head>
        <body onload="bad()"><h1>静态首页</h1>
        <img src="../icon.png?v=1" onerror="bad()">
        <a href="./other.html">下一页</a><a href="/index.php">原站</a>
        <a href="https://invalid.example/">外部</a>
        <img src="//invalid.example/file.jpg"><img src="../../../escape.png">
        <img src="../.hidden.png"><img src="/config.png"><img src="/bad.svg">
        <form action="/save"><input type="password"></form>
        <iframe src="/index.php"></iframe></body></html>'''.encode(),
    ROOT + '/pages/other.html': b'<a href="home.htm">home</a>',
    ROOT + '/main.css': b'h1 { color: rgb(13, 89, 37); } body { background: url("images/p.png"); }',
    ROOT + '/icon.png': b'\x89PNG\r\n\x1a\nsample',
    ROOT + '/images/p.png': b'\x89PNG\r\n\x1a\nbackground',
    ROOT + '/index.php': b'<?php echo "restricted"; ?>',
    ROOT + '/.hidden.png': b'restricted',
    ROOT + '/config.png': b'restricted',
    '/var/www/escape.png': b'restricted',
}


class Sftp:
    def __init__(self, files=DATA):
        self.files = files
        self.links = set()
        self.redirect = set()
        self.opened = []

    def get_channel(self):
        return self

    def close(self):
        pass

    def settimeout(self, value):
        pass

    def lstat(self, path):
        if path in self.links:
            mode = stat.S_IFLNK
        elif path in self.files:
            mode = stat.S_IFREG
        elif any(name.startswith(path + '/') for name in self.files):
            mode = stat.S_IFDIR
        else:
            raise FileNotFoundError()
        return SimpleNamespace(st_mode=mode, st_size=len(self.files.get(path, b'')))

    def normalize(self, path):
        return '/elsewhere' if path in self.redirect else path

    def open(self, path, mode):
        assert mode == 'rb'
        self.opened.append(path)
        return io.BytesIO(self.files[path])


def take(sftp):
    return Snapshot(sftp, (ROOT, HOME), threading.Event())


def report():
    return dict(root='/', mode='quick', databases=[], sshPeer={'host': '192.0.2.22', 'port': 22},
                sites=[dict(root=ROOT, entry=HOME, server='Nginx', path='/etc/nginx/nginx.conf',
                            webPorts='http/80 https/10443 http/22')])


class PreviewTests(unittest.TestCase):
    def test_links(self):
        data = report()
        self.assertEqual(catalog(data), {0: (ROOT, HOME)})
        self.assertTrue(data['sites'][0]['staticPreview'])
        self.assertEqual(data['sites'][0]['webUrls'], ['http://192.0.2.22/', 'https://192.0.2.22:10443/'])
        data['sshPeer']['host'] = '2001:db8::1'
        data['sites'][0]['entry'] = ROOT + '/index.php'
        self.assertEqual(catalog(data), {})
        self.assertEqual(data['sites'][0]['webUrls'][0], 'http://[2001:db8::1]/')
        data['sites'][0]['server'] = 'Docker · Nginx'
        catalog(data)
        self.assertEqual(data['sites'][0]['webUrls'], [])
        data['containers'] = [dict(mounts=[ROOT + ' → /usr/share/nginx/html（只读）'],
                                   ports=['9000 → 80/tcp', '127.0.0.1:8443 → 10443/tcp', '8000 → 53/udp'])]
        catalog(data)
        self.assertEqual(data['sites'][0]['webUrls'], ['http://[2001:db8::1]:9000/'])

    def test_disallowed_roots(self):
        for path in ('/', '/etc', '/usr', '/root', '/home/alice', '/home/alice/.ssh',
                     '/srv/config', '/srv/../foo', '/var/www/secret', '/var/www/uploads'):
            self.assertFalse(suitable(path, path + '/index.html'), path)
        self.assertFalse(suitable(ROOT, ROOT + '2/home.html'))
        self.assertFalse(suitable(ROOT, ROOT + '/index.php.html'))

    def test_content_and_relative_paths(self):
        sftp = Sftp()
        data = take(sftp)
        self.assertEqual(set(sftp.opened), {HOME, ROOT + '/pages/other.html', ROOT + '/main.css',
                                            ROOT + '/icon.png', ROOT + '/images/p.png'})
        self.assertEqual(len(data.files), 5)
        markup = data.files[data.prefix][1].decode()
        self.assertIn('静态首页', markup)
        self.assertIn('href="' + data.alias[ROOT + '/main.css'] + '"', markup)
        self.assertIn('src="' + data.alias[ROOT + '/icon.png'] + '"', markup)
        self.assertIn(data.alias[ROOT + '/images/p.png'].encode(), data.files[data.alias[ROOT + '/main.css']][1])
        for forbidden in ('<script', '<iframe', '<form', 'onload', 'onerror', 'refresh',
                          'invalid.example', 'restricted', 'index.php', 'bad()'):
            self.assertNotIn(forbidden, markup)

    def test_links_and_limits(self):
        for bad in (HOME, ROOT, '/var', '/var/www', ROOT + '/pages'):
            sftp = Sftp()
            sftp.links.add(bad)
            with self.assertRaises(PreviewError):
                take(sftp)
            self.assertFalse(sftp.opened)
        sftp = Sftp()
        sftp.redirect.add(HOME)
        with self.assertRaises(PreviewError):
            take(sftp)
        self.assertFalse(sftp.opened)
        for content in (b'', b'x' * 524289, b'<?php echo "source" ?>',
                        b'<title>SPA</title><div id="root"></div><script src="app.js"></script>'):
            with self.assertRaises(PreviewError):
                take(Sftp({HOME: content}))
        sftp = Sftp()
        sftp.links.add(ROOT + '/icon.png')
        self.assertEqual(take(sftp).skipped, 1)
        self.assertNotIn(ROOT + '/icon.png', sftp.opened)

    def test_recursive_css_imports_stay_in_snapshot(self):
        sftp = Sftp({HOME: b'<style>@import "/a.css";</style><h1>Home</h1>',
                     ROOT + '/a.css': b'@import "b.css";',
                     ROOT + '/b.css': b'@import url(a.css);'})
        data = take(sftp)
        self.assertEqual(len(data.files), 3)
        self.assertEqual(len(sftp.opened), 3)
        self.assertIn(data.alias[ROOT + '/b.css'].encode(), data.files[data.alias[ROOT + '/a.css']][1])

    def test_listener_and_expiry(self):
        snapshot = take(Sftp())
        expired = threading.Event()
        server = Preview(snapshot, lambda s: expired.set())
        def request(path, method='GET', **headers):
            client = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=2)
            try:
                client.request(method, path, headers=headers)
                r = client.getresponse()
                return r.status, r.read(), r.headers
            finally:
                client.close()
        try:
            status, body, headers = request(snapshot.prefix)
            self.assertEqual(status, 200)
            self.assertIn('静态首页'.encode(), body)
            self.assertIn("default-src 'none'", headers['Content-Security-Policy'])
            self.assertEqual(headers['Cache-Control'], 'no-store')
            self.assertEqual(request(snapshot.alias[ROOT + '/main.css'])[0], 200)
            self.assertEqual(request(snapshot.prefix, method='HEAD')[:2], (200, b''))
            for path in ('/', snapshot.prefix + '../', snapshot.prefix + '%2e%2e', snapshot.prefix + 'index.php'):
                self.assertEqual(request(path)[0], 404)
            self.assertEqual(request(snapshot.prefix, Host='invalid.example')[0], 404)
            self.assertEqual(request(snapshot.prefix, Origin='https://invalid.example')[0], 404)
            self.assertEqual(request(snapshot.prefix, **{'Sec-Fetch-Site': 'cross-site'})[0], 404)
            self.assertEqual(request(snapshot.prefix, method='POST')[0], 501)
            server.last = time.monotonic() - 1000
            self.assertTrue(expired.wait(2))
        finally:
            server.close()

    def test_bridge_binds_report_and_stops_on_exit(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import bridge
        events = Queue()
        context = bridge.Context({'shell': 'ssh', 'id': 1})
        context.active = True
        data = report()
        context.remember(data)
        try:
            with patch.object(bridge, 'emit', events.put), patch.object(bridge, '_sftp_session',
                    side_effect=lambda client: nullcontext(Sftp())):
                for rid, idx in (('unknown', 0), (data['resultId'], False), (data['resultId'], -1)):
                    context.handle(dict(op='sitePreview', resultId=rid, index=idx))
                    self.assertEqual(events.get(timeout=3)['type'], 'siteError')
                for _ in range(2):
                    context.handle(dict(op='sitePreview', resultId=data['resultId'], index=0, path='/etc'))
                    msg = events.get(timeout=3)
                    self.assertEqual(msg['type'], 'siteReady', msg)
                    self.assertEqual(msg['assets'], 4)
                    self.assertRegex(msg['url'], r'^http://127\.0\.0\.1:\d+/[a-f0-9]{32}/$')
                    current = context.preview
                    if _ == 0:
                        context.handle(dict(op='siteStop'))
                        self.assertEqual(events.get(timeout=3)['type'], 'siteStopped')
                        self.assertTrue(current.stopped.is_set())
                context.shutdown()
                self.assertTrue(current.stopped.is_set())
                self.assertEqual(context.site_targets, {})
                self.assertIsNone(context.preview)
        finally:
            context.shutdown()


if __name__ == '__main__':
    unittest.main()
