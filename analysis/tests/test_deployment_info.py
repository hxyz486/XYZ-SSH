"""Synthetic read-only deployment fixtures. Optional replay uses the local exercise image."""
from contextlib import ExitStack
from pathlib import Path
import os
import sys
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'site'), str(ROOT / 'tests')]
from remote import SftpTree
from server_info import service_info
from deployment_info import collect
from test_server_info import Files


class Memory(Files):
    def listdir_iter(self, path, read_aheads):
        for name in sorted({key[len(path)+1:].split('/')[0] for key in self.data if key.startswith(path+'/')}):
            item = self.lstat(path + '/' + name)
            item.filename = name
            yield item


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.fs = Memory()
        self.fs.data.update({
            '/etc/fstab': b'/dev/vda / xfs defaults 0 1\n/dev/vdb /opt ext4 defaults 0 2\n',
            '/usr/bin/env': b'\x7fELF\x02\x01' + bytes(12) + b'\xb7\x00more',
            '/etc/logrotate.conf': b'weekly\nrotate 4\ninclude /etc/logrotate.d\n/var/log/foo {\nmonthly\nrotate 1\n}',
            '/etc/logrotate.d/syslog': b'/var/log/messages\n{\ndaily\npostrotate\nrotate 8\nendscript\n}',
            '/etc/sysconfig/network-scripts/ifcfg-enp0s3': b'DEVICE="enp0s3"\nBOOTPROTO=dhcp\nONBOOT=yes\nOTHER=do-not-report',
            '/www/server/php/82/bin/php': b'never run',
            '/www/server/php/82/include/php/main/php_version.h': b'#define PHP_VERSION "8.2.4"',
            '/usr/local/mysql/bin/mysqld': b'never run',
            '/usr/local/mysql/include/mysql_version.h': b'#define MYSQL_SERVER_VERSION "8.0.36"',
            '/etc/nginx/nginx.conf': b'http {}',
            '/etc/nginx/conf.d/site.conf': b'server {root /var/www/p; access_log /var/log/site.log; location /a {access_log /var/log/skip.log;} }',
            '/var/www/p/Uploads/orders.xlsx': b'never open',
            '/var/www/p/Uploads/secret.xls': b'never open',
        })
        self.report = dict(sites=[
            dict(server='Nginx', path='/etc/nginx/conf.d/site.conf', root='/var/www/p', ports='80', name='shop'),
            dict(server='Nginx', path='/etc/nginx/nginx.conf', root='/www/server/phpmyadmin', ports='8089', name='phpmyadmin')
        ], basicInfo=[])

    def test_fields(self):
        tree = SftpTree(self.fs, threading.Event(), False)
        service_info(tree, self.report)
        collect(tree, self.report)
        values = {row['title']: row['value'] for row in self.report['basicInfo']}
        for key, expected in {'系统架构':'aarch64', '根文件系统':'xfs', 'syslog 日志轮转':'每天 · 保留 4 份',
                              'PHP CLI 版本':'8.2.4', 'MySQL 版本':'8.0.36', 'MySQL 安装位置':'/usr/local/mysql',
                              '网络接口':'enp0s3 · BOOTPROTO=dhcp · ONBOOT=yes', '站点访问日志':'/var/log/site.log',
                              '业务 Excel 文件':'/var/www/p/Uploads/orders.xlsx'}.items():
            self.assertEqual(values[key], expected)
        self.assertEqual(list(values.values()).count('8089'), 1)
        self.assertNotIn('do-not-report', str(self.report))
        self.assertNotIn('secret', str(self.report))
        self.assertNotIn('/var/log/skip.log', str(self.report))
        self.assertFalse(any(p.endswith(('.xlsx', '.xls', '/php', '/mysqld')) for p in self.fs.opened))

    def test_scope_and_missing_files(self):
        collect(SftpTree(self.fs, threading.Event(), False, '/var/www/p'), self.report)
        self.assertFalse(self.report['basicInfo'])
        self.assertFalse(self.fs.opened)
        self.fs.data = {}
        report = {}
        collect(SftpTree(self.fs, threading.Event(), False), report)
        self.assertFalse(report.get('basicInfo'))

    def test_panel_values_are_not_defaults(self):
        self.fs.data.update({
            '/www/server/panel/data/session_timeout.pl': b'7200\n',
            '/www/server/nginx/src/conf/nginx.conf': b'example',
            '/www/server/pure-ftpd/etc/pure-ftpd.conf': b'# Bind 0.0.0.0,21\nBind 0.0.0.0,2121\n',
            '/www/server/nginx/sbin/nginx': b'unread',
        })
        collect(SftpTree(self.fs,threading.Event(),False),self.report)
        values={row['title']:row['value'] for row in self.report['basicInfo']}
        self.assertEqual(values['宝塔面板超时时间'],'7,200 秒 · 2 小时')
        self.assertIn('/src/conf/',values['Nginx 源码目录配置'])
        self.assertEqual(values['Pure-FTPd'],'2121')
        self.assertNotIn('/www/server/nginx/sbin/nginx',self.fs.opened)
