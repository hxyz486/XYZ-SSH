"""Synthetic metadata and a temporary loopback SFTP server only."""
import hashlib
import io
from pathlib import Path
import posixpath as pp
import stat
import sys
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests'), str(ROOT / 'work' / 'deps')]
from file_inspect import inspect_files, InspectError, MAX_TEXT, MAX_HASH


def attrs(mode, size=0):
    return SimpleNamespace(st_mode=mode | 0o644, st_size=size, st_mtime=42, st_uid=1, st_gid=1)


class Server:
    def __init__(self):
        self.data = {}
        self.nodes = {'/':attrs(stat.S_IFDIR)}
        self.opened = []
        self.listed = []
        self.chunks = []
        self.alias = ''
        self.after_read = lambda: None

    def add(self, path, data=b'', mode=stat.S_IFREG):
        self.nodes[path] = attrs(mode, len(data))
        self.data[path] = data
        parent = pp.dirname(path)
        while parent not in self.nodes:
            self.nodes[parent] = attrs(stat.S_IFDIR)
            parent = pp.dirname(parent)

    def get_channel(self):
        return self

    def settimeout(self, seconds):
        self.timeout = seconds

    def lstat(self, path):
        if path not in self.nodes:
            raise OSError('do-not-output')
        return self.nodes[path]

    def normalize(self, path):
        return '/other' if path == self.alias else path

    def listdir_iter(self, path, read_aheads):
        self.listed.append(path)
        for name, entry in self.nodes.items():
            if name != '/' and pp.dirname(name) == path:
                yield SimpleNamespace(filename=pp.basename(name), **vars(entry))

    def open(self, path, mode):
        if mode != 'rb':
            raise AssertionError('read-only')
        self.opened.append(path)
        server = self

        class Stream(io.BytesIO):
            def read(self, length):
                server.chunks.append(length)
                result = super().read(length)
                server.after_read()
                return result

        return Stream(self.data[path])


class InspectionTests(unittest.TestCase):
    def setUp(self):
        self.fs = Server()
        self.stop = threading.Event()
        self.progress = []

    def call(self, kind, path='/site', query='report'):
        return inspect_files(self.fs, dict(op='fileInspect', action=kind, path=path, query=query),
                             self.stop, self.progress.append)

    def test_recursive_literal_name_never_opens_files(self):
        self.fs.add('/site/orders/[Report].csv', b'test')
        self.fs.add('/site/[report]/other.dat')
        self.fs.add('/site/Report.txt')
        self.fs.add('/site/Report.db')
        self.fs.add('/site/abc/[report]', mode=stat.S_IFLNK)
        self.fs.add('/site/pipe[report]', mode=stat.S_IFIFO)
        self.fs.add('/other/[report].csv')
        result = self.call('name', query='[report]')
        self.assertFalse(result['partial'])
        self.assertEqual({i['path'] for i in result['items']},
                         {'/site/orders/[Report].csv', '/site/[report]'})
        self.assertEqual({i['dir'] for i in result['items']}, {True, False})
        for row in result['items']:
            self.assertEqual(set(row), {'path', 'name', 'dir', 'link', 'size', 'mtime', 'mode'})
            self.assertEqual(row['mtime'], 42)
        self.assertFalse(self.fs.opened)
        self.assertNotIn('/other', self.fs.listed)
        self.assertTrue(self.progress)
        self.assertEqual([x['name'] for x in self.call('name', query='.db')['items']], ['Report.db'])

    def test_content_first_hit_encodings_and_no_material(self):
        for i, encoding in enumerate(('gb18030', 'utf-8-sig', 'utf-16')):
            self.fs.add(f'/site/items/{i}.txt', '名称\r\n新订单 12.50\r\n订单'.encode(encoding))
        self.fs.add('/site/ignored.bin', '订单'.encode())
        self.fs.add('/site/invalid.log', '订单\0'.encode())
        self.fs.add('/site/document.txt', '密码\n订单 omit-value'.encode())
        self.fs.add('/site/normal.csv', '订单,hello\napiKey=omit-value'.encode())
        self.fs.add('/site/normal.tsv', '订单,hello\nCookie: omit-value'.encode())
        for name in ('.env', 'private/readme.txt', 'credential.txt', '.ssh/id_rsa',
                     'auth.log', 'keys.txt', 'session.txt', 'id_ed25519', 'server.pfx',
                     'cert.pem.old', 'proc/1/cmdline.txt', 'dev/serial', 'settings/view.txt'):
            self.fs.add('/site/'+name, '订单 omit-value'.encode())
        result = self.call('content', query='订单')
        self.assertEqual(len(result['items']), 3)
        for item in result['items']:
            self.assertEqual((item['line'], item['snippet']), (2, '新订单 12.50'))
        self.assertNotIn('omit-value', str(result))
        self.assertEqual(set(self.fs.opened), {'/site/items/0.txt', '/site/items/1.txt',
                          '/site/items/2.txt', '/site/invalid.log', '/site/document.txt',
                          '/site/normal.csv', '/site/normal.tsv'})
        self.assertNotIn('/site/.ssh', self.fs.listed)
        self.assertNotIn('/site/proc', self.fs.listed)

    def test_ordinary_source_and_structured_text_excludes_configs_and_secret_documents(self):
        ordinary = {
            'index.html':'<h1>OrderTotal</h1>', 'layout.css':'.OrderTotal { color: red }',
            'forms.js':'let orderTotal = 25;', 'view.vue':'<template>{{ orderTotal }}</template>',
            'checkout.php':'<?php echo $orderTotal;', 'billing.py':'orderTotal = 25',
            'Billing.java':'int orderTotal = 25;', 'items.json':'{"OrderTotal":25}',
            'summary.xml':'<item>OrderTotal</item>', 'form.tsx':'<td>{orderTotal}</td>',
        }
        for name, line in ordinary.items():
            self.fs.add('/site/'+name, ('\n'+line).encode())
        for name in ('database.php', 'wp-config.php', 'settings.py', 'environment.ts',
                     'db.json', 'appsettings.json', 'application-prod.xml', 'config.js',
                     'DataSource.xml', 'credentials.json', 'private_key.py', 'keys.json'):
            self.fs.add('/site/'+name, b'orderTotal omit-value')
        for i, marker in enumerate(('{"accessKeyId": "omit-value"}', '<password>omit-value</password>',
                                    r'{"\u0070assword": "omit-value"}', 'jdbc:postgresql://localhost/',
                                    "Authorization: Bearer omit-value", "-----BEGIN PRIVATE KEY-----")):
            self.fs.add(f'/site/other{i}.json', ('orderTotal\n'+marker).encode())
        result = self.call('content', query='orderTotal')
        self.assertEqual({x['name'] for x in result['items']}, set(ordinary))
        self.assertTrue(all(x['line'] == 2 and '<' not in x['snippet'] for x in result['items']))
        self.assertNotIn('omit-value', str(result))
        self.assertEqual([p for p in self.fs.opened if not pp.basename(p).startswith('other')],
                         ['/site/'+name for name in ordinary])

    def test_component_scope_and_query_rejections(self):
        self.fs.add('/site/inside/data.txt')
        self.fs.nodes['/site/inside'] = attrs(stat.S_IFLNK)
        for path in ('../site', '/site/../site', '/sys/kernel', '/proc/1', '/site/.ssh',
                     '/site/inside', '/site//inside', '/site/./inside', '/site\x00', None):
            with self.subTest(path=path), self.assertRaises(InspectError):
                self.call('name', path)
        with self.assertRaises(InspectError):
            self.call('hash', '/site/inside/data.txt')
        self.fs.alias = '/site'
        with self.assertRaises(InspectError):
            self.call('content')
        for q in ('passWord', 'TOKEN', '密钥', '密码', 'session', 'api_key', 'cookies',
                  'private-key', 'id_rsa', 'keyring', 'a\nb', ' ', 'x'*129, ['text']):
            with self.subTest(query=q), self.assertRaises(InspectError):
                self.call('content', query=q)
        with self.assertRaises(InspectError) as err:
            self.call('hash', '/not-present')
        self.assertNotIn('do-not-output', str(err.exception))
        self.assertFalse(self.fs.opened)

    def test_search_limits_preserve_earlier_results(self):
        self.fs.add('/site/report.txt', b'report')
        self.fs.add('/site/report2.txt', b'second report')
        self.fs.add('/site/report3.txt', b'')
        self.fs.nodes['/site/report3.txt'].st_size = MAX_TEXT+1
        for key, action in [('MAX_HITS', 'name'), ('MAX_ENTRIES', 'content')]:
            with self.subTest(key=key), patch('file_inspect.'+key, 1):
                result = self.call(action)
                self.assertTrue(result['partial'])
                self.assertEqual([r['path'] for r in result['items']], ['/site/report.txt'])
        with patch('file_inspect.MAX_TOTAL', 7):
            self.assertTrue(self.call('content')['partial'])
        self.assertTrue(self.call('content')['partial'])
        self.assertNotIn('/site/report3.txt', self.fs.opened)
        self.fs.add('/site/subdir/report')
        with patch('file_inspect.MAX_DIRS', 1):
            self.assertTrue(self.call('name')['partial'])
        with patch('file_inspect.time.monotonic', side_effect=[0, 0, 61]):
            result = self.call('name')
            self.assertTrue(result['partial'])
            self.assertIn('时间', result['message'])

    def test_integrity_stream_and_empty(self):
        for data in (b'', bytes(range(256))*2049):
            self.fs.add('/demo.bin', data)
            result = self.call('hash', '/demo.bin')
            self.assertEqual(result['size'], len(data))
            self.assertEqual(result['hashes'], {
                name:hashlib.new(name, data, usedforsecurity=False).hexdigest().upper()
                for name in ('MD5', 'SHA-1', 'SHA-256')})
            self.assertTrue(all(0 < n <= 128*1024 for n in self.fs.chunks))
        self.fs.nodes['/demo.bin'].st_size = MAX_HASH+1
        self.fs.opened.clear()
        with self.assertRaises(InspectError):
            self.call('hash', '/demo.bin')
        self.assertFalse(self.fs.opened)

    def test_mutation_cancellation_and_timeout_never_finish_a_hash(self):
        path = '/site/example.txt'
        self.fs.add(path, b'report')
        with patch('file_inspect.time.monotonic', side_effect=[0, 0, 301]):
            with self.assertRaises(InspectError):
                self.call('hash', path)
        for size in (3, 9):
            self.fs.nodes[path].st_size = size
            with self.assertRaises(InspectError):
                self.call('hash', path)
        self.fs.nodes[path].st_size = 6
        self.fs.after_read = lambda: setattr(self.fs.nodes[path], 'st_mtime', self.fs.nodes[path].st_mtime+1)
        with self.assertRaises(InspectError):
            self.call('hash', path)
        result = self.call('content')
        self.assertFalse(result['items'])
        self.assertTrue(result['partial'])
        self.fs.after_read = self.stop.set
        with self.assertRaisesRegex(InspectError, '停止'):
            self.call('hash', path)
        with self.assertRaisesRegex(InspectError, '停止'):
            self.call('name')

    def test_loopback_read_only(self):
        import paramiko
        from test_transport import Lab
        from transport import _sftp_session
        with TemporaryDirectory() as temp:
            lab = Lab(Path(temp) / 'sftp')
            target = lab.root / 'demo.txt'
            target.write_bytes(b'hello\nreport 25\n')
            before = target.stat()
            try:
                with paramiko.SSHClient() as client:
                    client.get_host_keys().add(f'[127.0.0.1]:{lab.port}', lab.key.get_name(), lab.key)
                    client.connect('127.0.0.1', port=lab.port, username='fixture', password=lab.password,
                                   look_for_keys=False, allow_agent=False, timeout=5)
                    for action in ('name', 'content', 'hash'):
                        with _sftp_session(client) as server:
                            self.fs = server
                            result = self.call(action, '/demo.txt' if action == 'hash' else '/',
                                               'demo' if action == 'name' else 'report')
                            if action == 'hash':
                                self.assertEqual(result['hashes']['SHA-256'],
                                                 hashlib.sha256(target.read_bytes()).hexdigest().upper())
                            else:
                                self.assertEqual([row['name'] for row in result['items']], ['demo.txt'])
            finally:
                lab.close()
            self.assertEqual(target.stat().st_mtime_ns, before.st_mtime_ns)
            self.assertEqual(target.read_bytes(), b'hello\nreport 25\n')


if __name__ == '__main__':
    unittest.main()
