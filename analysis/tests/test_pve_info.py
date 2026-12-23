"""Exercise remote analysis with a synthetic, read-only PVE SFTP tree."""
import io
import json
from pathlib import Path
import posixpath as pp
import stat
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / 'site')]
from engine import progress_sink
from pve_info import ACL, COROSYNC, DUMP, GROUP, INDEX, ISSUE, MEMBERS, NET, NODES, STORAGE, TASKS, VERSION
from remote import Cancelled, RemoteReader, SftpTree

QEMU = NODES + '/alpha/qemu-server/101.conf'
LXC = NODES + '/beta/lxc/201.conf'
BACKUP = DUMP + '/vzdump-qemu-101-2024_01_02-10_32_44.vma.zst'
UUID = 'fed403b6-a327-4f35-bc01-1d6ccfbda282'


class Sftp:
    def __init__(self):
        self.data = {
            VERSION: "sub version {\n    return '8.2-4';\n}\n",
            ISSUE: 'Welcome to the Proxmox Virtual Environment\n   https://192.0.2.5:8006/\n',
            MEMBERS: json.dumps({'nodename': 'alpha', 'cluster': {'name': 'east', 'nodes': 2, 'quorate': 1},
                'nodelist': {'alpha': {'ip': '192.0.2.5', 'online': 1}, 'beta': {'ip': '192.0.2.6', 'online': 0}}}),
            INDEX: json.dumps({'version': 17, 'ids': {
                '101': {'node': 'alpha', 'type': 'qemu'}, '201': {'node': 'beta', 'type': 'lxc'},
                '103': {'node': 'gamma', 'type': 'qemu'}, '105': {'node': '../priv', 'type': 'qemu'}}}),
            STORAGE: 'dir: local\n\tpath /var/lib/vz\n\tcontent iso,backup\n\nlvmthin: local-lvm\n\tvgname pve\n\tthinpool data\n\tpassword PRIVATE\n',
            NET: ('auto vmbr0\niface vmbr0 inet static\n  address 192.0.2.5/27\n  gateway 192.0.2.1\n'
                  '  bridge-ports eno1\n  post-up PRIVATE\nauto vmbr1\niface vmbr1 inet static\n'
                  '  address 10.10.19.8\n  netmask 255.255.240.0\n  bridge-ports none\n'
                  'iface vmbr0 inet6 static\n  address 2001:db8::20/64\n'),
            QEMU: ('name: app\ncores: 2\nsockets: 2\nmemory: 4096\nostype: l26\n'
                   'scsi0: local-lvm:vm-101-disk-0,size=32G\nnet0: virtio=F0:32:56:00:00:01,bridge=vmbr0,tag=3\n'
                   'smbios1: uuid=' + UUID + '\ncipassword: PRIVATE\nargs: PRIVATE\n'
                   '[PENDING]\ncores: 8\nname: PRIVATE\n[before]\nsnaptime: 1704067200\nname: PRIVATE\n'
                   'scsi0: local-lvm:PRIVATE\n[after]\nsnaptime: 1704070800\n'),
            LXC: ('hostname: web\nmemory: 512\nswap: 256\nrootfs: local-lvm:vm-201-disk-0,size=8G\n'
                  'net0: name=eth0,bridge=vmbr1,hwaddr=F0:22:45:00:01:99,ip=10.10.19.23/20,type=veth\n'),
            ACL: ('user:PRIVATE@pam:1:0::::::\nacl:1:/vms/101:PRIVATE@pam,@staff,other@pve!PRIVATE:PVEVMAdmin:\n'
                  'acl:0:/vms/101:PRIVATE@pam:AnotherRole:\nacl:1:/vms/101:second@pve:NoAccess:\n'
                  'acl:0:/vms/201:someone@pve,other@pam:PVEVMUser:\nacl:1:/vms:inherited@pam:Admin:\n'),
            TASKS: ('UPID:alpha:0000FAFF:00045678:65920080:qmdestroy:999:PRIVATE@pam: 65920081 OK\n'
                    'UPID:beta:0000FAFF:00045678:65920082:download::PRIVATE@pam: 6592008A PRIVATE\n'
                    'unrelated PRIVATE\n'),
            BACKUP: 'PRIVATE',
            BACKUP + '.log': 'PRIVATE',
            '/etc/pve/priv/shadow.cfg': 'PRIVATE',
            '/etc/pve/priv/token.cfg': 'PRIVATE',
            '/var/lib/pve-cluster/config.db': 'PRIVATE',
            '/etc/pve/nodes/alpha/qemu-server/103.conf.bak': 'PRIVATE',
        }
        self.symlinks = {'/etc/pve/nodes/alpha/qemu-server/666.conf'}
        self.opened = []

    def get_channel(self):
        return self

    def settimeout(self, seconds):
        pass

    def lstat(self, path):
        if path in self.symlinks:
            mode = stat.S_IFLNK
        elif path in self.data:
            mode = stat.S_IFREG
        elif any(name.startswith(path + '/') for name in self.data):
            mode = stat.S_IFDIR
        else:
            raise FileNotFoundError(2, 'missing')
        return SimpleNamespace(filename=pp.basename(path), st_mode=mode, st_size=len(self.data.get(path, '').encode()))

    def listdir_iter(self, path, read_aheads):
        names = {p[len(path) + 1:].split('/')[0] for p in set(self.data) | self.symlinks if p.startswith(path + '/')}
        for name in sorted(names):
            yield self.lstat(pp.join(path, name))

    def open(self, path, mode):
        if mode != 'rb' or path in self.symlinks or path.startswith('/etc/pve/priv/') or path.startswith(DUMP):
            raise AssertionError('unexpected file access')
        self.opened.append(path)
        return io.BytesIO(self.data[path].encode())


class PveTests(unittest.TestCase):
    def setUp(self):
        self.sftp = Sftp()
        self.token = progress_sink.set(lambda _: None)
        self.addCleanup(progress_sink.reset, self.token)

    def read(self, scope='/', deep=False, limit=None):
        self.sftp.opened.clear()
        tree = SftpTree(self.sftp, threading.Event(), deep, scope)
        if limit is not None:
            tree.limit = limit
        with patch('socket.socket.connect', side_effect=AssertionError('unexpected connection')):
            r = RemoteReader(tree, 'offline', deep).run()
        self.assertTrue(all(tree.allowed(path) for path in self.sftp.opened))
        self.assertNotIn('PRIVATE', str(r))
        self.assertLessEqual(tree.bytes, tree.limit)
        self.assertEqual(sum(s['readBytes'] for s in r['collection']['stages']), tree.bytes)
        self.assertEqual(sum(s['requests'] for s in r['collection']['stages']), tree.requests)
        self.assertFalse(any('部分内容读取失败' in w or 'Error' in w for w in r['warnings']), r['warnings'])
        self.assertNotIn('questions', r)
        self.report = r
        return {f['title']: f['value'] for f in r['basicInfo'] if f['group'] == GROUP}

    def test_host_inventory(self):
        for deep in (False, True):
            facts = self.read(deep=deep)
            self.assertFalse(self.report['warnings'])
            self.assertEqual(facts['PVE 版本'], '8.2-4')
            self.assertEqual(facts['管理地址'], 'https://192.0.2.5:8006')
            self.assertEqual(facts['本机节点'], 'alpha')
            self.assertIn('已达到法定票数', facts['集群'])
            self.assertIn('离线', facts['节点 beta'])
            self.assertIn('网段 10.10.16.0/20', facts['网桥 vmbr1'])
            self.assertIn('网段 192.0.2.0/27', str(self.report))
            self.assertIn('网段 2001:db8::/64', str(self.report))
            self.assertIn('thinpool data', facts['存储 local-lvm'])
            self.assertEqual(facts['QEMU 虚拟机'], '2 个 · VMID 101、103')
            self.assertEqual(facts['LXC 容器'], '1 个 · VMID 201')
            for v in [UUID, '2 核', '2 插槽', '4096 MiB', '32G', 'vmbr0', 'VLAN 3', 'F0:32:56:00:00:01']:
                self.assertIn(v, facts['QEMU 101'])
            self.assertNotIn('8 核', facts['QEMU 101'])
            self.assertIn('gamma', facts['QEMU 103'])
            self.assertIn('10.10.19.23/20', facts['LXC 201'])
            self.assertIn('8G', facts['LXC 201'])
            self.assertIn('2 个 · before · 2024-01-01 08:00:00 UTC+8', facts['QEMU 101 快照'])
            self.assertIn('2024-01-02 10:32:44', facts['QEMU 101 备份'])
            self.assertEqual(facts['VM 101 直接授权'], '1 个用户')
            self.assertEqual(facts['VM 201 直接授权'], '2 个用户')
            self.assertIn('2024-01-01 08:00:01 UTC+8 · 成功', facts['删除虚拟机 999'])
            self.assertIn('未确认成功', facts['下载'])
            self.assertEqual(set(self.sftp.opened), {VERSION, ISSUE, MEMBERS, INDEX, NET, QEMU, LXC, STORAGE, TASKS, ACL})

    def test_scopes(self):
        facts = self.read(QEMU, deep=True)
        self.assertEqual(self.sftp.opened, [QEMU])
        self.assertEqual(set(facts), {'QEMU 虚拟机', 'QEMU 101', 'QEMU 101 快照'})
        self.assertIn('LXC 201', self.read(NODES + '/beta'))
        self.assertEqual(self.sftp.opened, [LXC])
        self.assertIn('QEMU 101 备份', self.read(DUMP))
        self.assertFalse(self.sftp.opened)
        self.assertEqual(self.read('/etc/pve/priv', deep=True), {})
        self.assertFalse(self.sftp.opened)
        self.assertEqual(self.read('/srv'), {})
        self.assertFalse(self.sftp.opened)
        self.assertIn('VM 101 直接授权', self.read('/etc/pve'))
        self.assertNotIn(TASKS, self.sftp.opened)
        self.assertNotIn(NET, self.sftp.opened)

    def test_malformed_and_fallback(self):
        self.sftp.data[INDEX] = 'bad data'
        self.sftp.data[MEMBERS] = '{"cluster":{"name":[]}}'
        self.sftp.data[COROSYNC] = 'totem {\n cluster_name: test01\n}\nnodelist {\n node {\n  name: east\n  ring0_addr: 192.0.2.11\n }\n}'
        self.sftp.data[QEMU] = 'x' * (128 * 1024 + 1)
        self.sftp.data[VERSION] = 'missing'
        self.sftp.data['/var/lib/dpkg/status'] = ('Package: pve-manager\nStatus: install ok installed\nVersion: 8.1.9-2\n')
        facts = self.read()
        self.assertEqual(facts['PVE 版本'], '8.1.9-2')
        self.assertEqual(facts['集群名称'], 'test01')
        self.assertEqual(facts['节点 east'], '192.0.2.11')
        self.assertIn('仅有配置索引', facts['QEMU 101'])
        self.assertNotIn(QEMU, self.sftp.opened)
        self.assertTrue(self.report['warnings'])
        self.read(limit=100)

    def test_non_pve_and_cancel(self):
        self.sftp.data = {ISSUE: 'Linux', NET: 'iface vmbr0 inet dhcp'}
        self.assertEqual(self.read(), {})
        self.assertNotIn('Proxmox VE', str(self.report))
        tree = SftpTree(self.sftp, threading.Event(), True, '/')
        tree.stop.set()
        with self.assertRaises(Cancelled):
            RemoteReader(tree, 'cancel', True).run()


if __name__ == '__main__':
    unittest.main()
