"""Unit tests plus an optional, offline replay of the second server image."""
import json
from contextlib import ExitStack
import os
from pathlib import Path
import socket
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from container_info import enrich_containers

BASE = '/var/lib/docker/containers/' + 'a' * 64
CONFIG = BASE + '/config.v2.json'
HOST = BASE + '/hostconfig.json'
EXPECTED = {'name', 'image', 'purpose', 'state', 'ports', 'mounts', 'network',
            'started', 'finished', 'project', 'path', 'hostPath'}


class Tree:
    def __init__(self, config, host=None):
        self.data = {CONFIG: json.dumps(config).encode()}
        if host is not None:
            self.data[HOST] = json.dumps(host).encode()
        self.opened = []
        self.scope = '/'

    def allowed(self, p):
        return p.startswith(self.scope)

    def exists(self, p):
        assert self.allowed(p)
        return p in self.data

    def size(self, p):
        return len(self.data[p])

    def read(self, p, n):
        assert p in (CONFIG, HOST)
        self.opened.append(p)
        return self.data[p][:n]


def read(tree):
    item = dict(kind='容器', path=CONFIG)
    report = {'items': [item, item, dict(kind='系统', path=HOST),
                        dict(kind='容器', path='/var/lib/docker/containers/../config.v2.json'),
                        dict(kind='容器', path='/other/containers/a/config.v2.json')]}
    assert enrich_containers(tree, report) is report
    return report['containers']


class ContainerTests(unittest.TestCase):
    def test_snapshot(self):
        cfg = dict(Name='/nginx-admin', Config=dict(Image='nginx:1.24', Env=['X=do-not-save'],
                   Labels={'com.docker.compose.project': 'demo', 'debug': 'do-not-save'}),
                   State=dict(Running=True, StartedAt='2025-01-01T20:21:22.123456789Z',
                              FinishedAt='0001-01-01T00:00:00Z'),
                   MountPoints={'/docs': {'Source': '/srv/www', 'RW': False}},
                   NetworkSettings={'Ports': {'80/tcp': [{'HostIp': '0.0.0.0', 'HostPort': '8080'}],
                                              '90/tcp': None}})
        host = dict(NetworkMode='bridge', Binds=['/srv/www/:/docs/:ro', '/run/secrets/do-not-save:/secret'],
                    PortBindings={'80/tcp': [{'HostIp': '', 'HostPort': '8080'}]})
        t = Tree(cfg, host)
        row, = read(t)
        self.assertEqual(set(row), EXPECTED)
        self.assertEqual(t.opened, [CONFIG, HOST])
        self.assertEqual(row['name'], 'nginx-admin')
        self.assertEqual(row['hostPath'], HOST)
        self.assertEqual(row['project'], 'demo')
        self.assertEqual(row['network'], 'bridge')
        self.assertEqual(row['ports'], ['8080 → 80/tcp'])
        self.assertEqual(row['mounts'], ['/srv/www → /docs（只读）'])
        self.assertEqual(row['started'], '2025-01-02 04:21:22 UTC+8')
        self.assertEqual(row['finished'], '')
        self.assertEqual(row['state'], '运行中（配置快照）')
        self.assertNotIn('do-not-save', json.dumps(row))

    def test_missing_host_and_dynamic_ports(self):
        ports = {'53/udp': [{'HostIp': '::1', 'HostPort': '1053'}],
                 '80/tcp': [{'HostIp': '127.0.0.1', 'HostPort': 9000}],
                 '10000/udp': [{'HostIp': 'not-an-address', 'HostPort': '7'}],
                 '65536/tcp': [{'HostPort': '1'}], '90/tcp': None}
        cfg = dict(Name='/cache', Config={'Image': 'redis'}, NetworkSettings={'Ports': ports},
                   State={'Running': True, 'Paused': True})
        expected = ['[::1]:1053 → 53/udp', '127.0.0.1:9000 → 80/tcp']
        self.assertEqual(read(Tree(cfg))[0]['ports'], expected)
        host = dict(PortBindings={'80/tcp': [{'HostPort': '0'}]})
        row, = read(Tree(cfg, host))
        self.assertEqual(row['ports'], expected)
        self.assertIn('暂停', row['state'])

    def test_untrusted_inputs(self):
        cfg = dict(Name='/safe', Config=dict(Image='user:do-not-save@registry.example/image',
                   Labels={'com.docker.compose.project': 'password=do-not-save'}),
                   MountPoints={'/tmp': {'Source': '/etc/private-key/do-not-save'}})
        host = dict(Binds=['/root/.ssh:/ssh', '/a/../b:/bad', '/srv/app:/ok:rw'],
                    Mounts=[dict(Source='db-volume', Target='/var/data', ReadOnly=True)])
        row, = read(Tree(cfg, host))
        self.assertNotIn('do-not-save', json.dumps(row))
        self.assertEqual(row['mounts'], ['db-volume → /var/data（只读）', '/srv/app → /ok（读写）'])
        self.assertEqual(row['state'], '状态未知（配置快照）')

    def test_limits_and_scope(self):
        tree = Tree(dict(Name='/demo'), dict(NetworkMode='host'))
        tree.scope = CONFIG
        self.assertEqual(read(tree)[0]['hostPath'], '')
        self.assertEqual(tree.opened, [CONFIG])
        tree.scope = '/some/other/project'
        self.assertEqual(read(tree), [])
        tree.scope = '/'
        tree.data[CONFIG] = b'{' + b' ' * (256 * 1024)
        self.assertEqual(read(tree), [])
        self.assertEqual(tree.opened, [CONFIG])
        tree.data[CONFIG] = b'{'
        self.assertEqual(read(tree), [])
        tree.data[CONFIG] = b'{"Name":"/demo"}'
        tree.limit = 1
        self.assertEqual(read(tree), [])


if __name__ == '__main__':
    unittest.main()
