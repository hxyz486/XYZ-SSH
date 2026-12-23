"""Run with python -B -m unittest discover -s analysis/site."""
import json
import posixpath as pp
import unittest

from site_inspect import inspect_sites


class Tree:
    def __init__(self, files):
        self.data = files
        self.reads = []
        self.folders = set()
        for name in files:
            parent = pp.dirname(name)
            while parent != '/':
                self.folders.add(parent)
                parent = pp.dirname(parent)

    def files(self, directory):
        return (p for p in self.data if pp.dirname(p) == directory)

    def dirs(self, directory):
        return (p for p in self.folders if pp.dirname(p) == directory)

    def isdir(self, path):
        if path == '/var/www/blocked':
            raise PermissionError('sensitive diagnostic')
        return path in self.folders

    def exists(self, path):
        return path in self.data or path in self.folders

    def size(self, path):
        return len(self.data[path].encode())

    def text(self, path, size):
        self.reads.append(path)
        return self.data[path][:size]


class TestSiteInspector(unittest.TestCase):
    def inspect(self, files):
        self.tree = Tree(files)
        self.report = {}
        records = inspect_sites(self.tree, self.report, 'SSH')
        for row in records:
            self.assertEqual(set(row), {
                'name', 'server', 'status', 'root', 'entry', 'path',
                'dependency', 'relation', 'advice', 'volume', 'ports', 'webPorts'
            })
            self.assertTrue(all(isinstance(value, str) for value in row.values()))
        return records

    def test_ports_belong_to_each_host(self):
        rows = self.inspect({
            '/etc/nginx/nginx.conf': """
                http { upstream api {server 127.0.0.1:7000;}
                server { server_name first.test; listen 80; listen [::]:443 ssl;
                         listen 0; listen 88888; root /srv/foo; }
                server { server_name second.test; listen 127.0.0.1:9010;
                         # listen 123;
                         location / { proxy_pass http://api; } } }""",
            '/etc/apache2/sites-available/shop.conf': """
                <VirtualHost *:8000 [::1]:8443>
                    ServerName shop.test
                    DocumentRoot /srv/foo
                </VirtualHost>"""
        })
        self.assertEqual({x['name']:x['ports'] for x in rows},
                         {'first.test':'80、443', 'second.test':'9010', 'shop.test':'8000、8443'})
        self.assertEqual({x['name']:x['webPorts'] for x in rows},
                         {'first.test':'http/80 https/443', 'second.test':'', 'shop.test':'http/8000'})

    def test_nonstandard_tls_ports(self):
        rows = self.inspect({
            '/etc/nginx/nginx.conf': 'server {listen 1443 ssl; root /srv/www; }',
            '/etc/apache2/sites-available/test.conf': '<VirtualHost *:444>\nSSLEngine on\nDocumentRoot /srv/www\n</VirtualHost>'
        })
        self.assertEqual({r['webPorts'] for r in rows}, {'https/1443', 'https/444'})

    def test_virtual_hosts(self):
        records = self.inspect({
            '/etc/nginx/nginx.conf': """
                http {
                    upstream backend { server server1; server server2 backup; }
                    server { server_name one.example;
                      root "/var/www/test path";
                      location /api { proxy_pass http://backend; }
                      location / { index home.php index.html; }
                      # root /var/www/not-real;
                    }
                    server { server_name two.example;
                      location / { root /var/www/two; try_files $uri /index.html; }
                      location /foo { root /tmp; }
                    }
                }""",
            '/var/www/test path/home.php': 'No PHP read',
            '/var/www/two/index.html': 'No HTML read',
        })
        self.assertEqual([r['name'] for r in records], ['one.example', 'two.example'])
        self.assertEqual(records[0]['entry'], '/var/www/test path/home.php')
        self.assertIn('2 个后端条目', records[0]['relation'])
        self.assertIn('PHP', records[0]['dependency'])
        self.assertEqual(records[1]['entry'], '/var/www/two/index.html')
        self.assertIn('回退', records[1]['relation'])
        self.assertEqual(self.tree.reads, ['/etc/nginx/nginx.conf'])

    def test_no_sensitive_files_or_values(self):
        rows = self.inspect({
            '/etc/nginx/conf.d/api.conf': """
            server { server_name api.example; auth_basic_user_file /etc/nginx/.htpasswd;
              ssl_certificate_key /etc/nginx/private.key;
              include /etc/nginx/secrets.conf;
              location / { proxy_pass http://name:do-not-print@internal.example/; }
              proxy_set_header Authorization "Bearer do-not-print";
            }""",
            '/etc/nginx/conf.d/secrets.conf': 'do-not-print',
            '/etc/nginx/.htpasswd': 'do-not-print',
            '/etc/nginx/private.key': 'do-not-print',
            '/etc/nginx/secrets.conf': 'do-not-print',
        })
        self.assertEqual(self.tree.reads, ['/etc/nginx/conf.d/api.conf'])
        self.assertEqual(rows[0]['status'], '代理配置')
        self.assertNotIn('do-not-print', json.dumps(rows))
        self.assertNotIn('internal.example', json.dumps(rows))

    def test_docker_bind_and_alias(self):
        rows = self.inspect({
            '/var/lib/docker/containers/id/hostconfig.json': json.dumps({'Binds': [
                '/srv/app/site.conf:/etc/nginx/conf.d/default.conf:ro',
                '/srv/app/dist:/usr/share/nginx/html',
                '/srv/other:/usr/share/nginx/html/images',
            ]}),
            '/var/lib/docker/containers/id/config.v2.json': 'must not read env',
            '/srv/app/site.conf': """server {
                location / { root /usr/share/nginx/html; index index.htm; }
                location /images { alias /usr/share/nginx/html/images/; }
            }""",
            '/srv/app/dist/index.htm': '',
            '/srv/other/image.png': '',
        })
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['entry'], '/srv/app/dist/index.htm')
        self.assertIn('映射 1', rows[0]['relation'])
        self.assertNotIn('未确认', rows[0]['advice'])
        self.assertEqual(self.tree.reads, [
            '/var/lib/docker/containers/id/hostconfig.json', '/srv/app/site.conf'
        ])

    def test_apache_and_nginx_same_root(self):
        rows = self.inspect({
            '/www/server/panel/vhost/apache/app.conf': """
              <VirtualHost *:80>
              ServerName app.example
              DocumentRoot "/www/wwwroot/thing/public"
              DirectoryIndex index.php
              </VirtualHost>""",
            '/www/server/panel/vhost/nginx/app.conf': """
              server { server_name app.example; root /www/wwwroot/thing/public;
              include enable-php-82.conf; index index.php; }""",
            '/www/wwwroot/thing/public/index.php': '',
            '/www/wwwroot/thing/thinkphp/base.php': '',
        })
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertIn('同一目录', row['relation'])
            self.assertIn('ThinkPHP', row['dependency'])
        self.assertTrue(any('PHP 8.2' in row['dependency'] for row in rows))

    def test_unresolved_candidates(self):
        rows = self.inspect({
            '/etc/nginx/sites-available/old': """
              server { server_name old.example; root /var/www/blocked; }
              server { server_name another.example; root /var/www/absent; }
              server { server_name dynamic.example; root /var/www/$host; }
              server { server_name traversal.example; root /var/www/../../etc; }
            """,
        })
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(row['status'] == '目录未确认' for row in rows))
        self.assertTrue(all('启用情况未确认' in row['relation'] for row in rows))
        self.assertTrue(self.report['warnings'])
        self.assertNotIn('sensitive diagnostic', json.dumps(self.report))

    def test_no_configuration(self):
        self.assertEqual(self.inspect({'/var/www/example/index.html': ''}), [])
        self.assertEqual(self.tree.reads, [])


if __name__ == '__main__':
    unittest.main()
