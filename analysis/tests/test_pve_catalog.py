"""A pmxcfs database with secrets next to legitimate inventory, and optional E01 replay."""
from contextlib import ExitStack
import io
import os
from pathlib import Path
import sqlite3
import stat
import sys
import threading
from types import SimpleNamespace
import unittest

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / 'site'), str(HERE / 'tests')]
from pve_catalog import DB
from pve_info import HISTORY, IMAGES, ISO, TASKS, VERSION, ISSUE, NET, inspect_pve
from remote import RemoteReader, SftpTree
from test_pve_info import Sftp


def catalog():
    db = sqlite3.connect(':memory:')
    try:
        db.execute('pragma page_size=1024')
        db.execute('CREATE TABLE tree (inode INTEGER PRIMARY KEY NOT NULL, parent INTEGER, version INTEGER, '
                   'writer INTEGER, mtime INTEGER, type INTEGER, name TEXT, data BLOB)')
        data = [
            (1, 0, 4, 'nodes', None), (2, 1, 4, 'north', None),
            (3, 2, 4, 'qemu-server', None), (4, 2, 4, 'lxc', None),
            (5, 3, 8, '321.conf', b'name: app\nmemory: 2048\ncores: 2\nscsi0: local:321/vm-321-disk-0.qcow2,size=10G\n'),
            (6, 4, 8, '322.conf', b'hostname: box\ncores: 1\n'),
            (7, 0, 8, 'storage.cfg', b'dir: local\n\tpath /var/lib/vz\n'),
            (8, 0, 4, 'priv', None), (9, 8, 8, '321.conf', b'NO-READ-' * 60),
            (10, 0, 8, 'user.cfg', b'NO-READ-' * 60),
            (11, 8, 8, 'storage.cfg', b'NO-READ-' * 1400),
            (12, 0, 8, 'other', b'NO-READ-' * 60)]
        db.executemany('INSERT INTO tree VALUES (?, ?, 1, 0, 1704067200, ?, ?, ?)', data)
        db.commit()
        return db.serialize()
    finally:
        db.close()


class SparseSftp(Sftp):
    def __init__(self):
        super().__init__()
        self.blob = catalog()
        self.data = {DB: '', HISTORY + '/301': '', HISTORY + '/321': '',
                     IMAGES + '/321/vm-321-disk-0.qcow2': 'NO-READ-', ISO + '/os.iso': 'NO-READ-'}

    def lstat(self, path):
        if path == DB:
            return SimpleNamespace(filename='config.db', st_mode=stat.S_IFREG, st_size=len(self.blob))
        return super().lstat(path)

    def open(self, path, mode):
        if path != DB or mode != 'rb':
            raise AssertionError('not a config catalog')
        self.opened.append(path)

        class Guard(io.BytesIO):
            def read(self, n=-1):
                data = super().read(n)
                if b'NO-READ-' in data or n < 0:
                    raise AssertionError('unexpected blob')
                return data
        return Guard(self.blob)


def run(sftp, scope='/', deep=False, budget=None):
    t = SftpTree(sftp, threading.Event(), deep, scope)
    if budget is not None:
        t.limit = budget
    reader = RemoteReader(t, 'offline', deep)
    inspect_pve(reader)
    return {row['title']: row['value'] for row in reader.r['basicInfo']}, reader.r['warnings'], t


class CatalogTests(unittest.TestCase):
    def test_sparse_inventory(self):
        sftp = SparseSftp()
        facts, warnings, t = run(sftp)
        self.assertEqual(warnings, [])
        self.assertEqual(sftp.opened, [DB])
        self.assertLess(t.bytes, len(sftp.blob) // 3)
        self.assertEqual(facts['QEMU 虚拟机'], '1 个 · VMID 321')
        self.assertEqual(facts['LXC 容器'], '1 个 · VMID 322')
        self.assertIn('10G', facts['QEMU 321'])
        self.assertIn('north · box', facts['LXC 322'])
        self.assertIn('path /var/lib/vz', facts['存储 local'])
        self.assertIn('301、321', facts['历史监控 VMID'])
        self.assertIn('vm-321-disk-0.qcow2', facts['本地磁盘 321'])
        self.assertIn('os.iso', facts['ISO 安装介质'])
        self.assertNotIn('NO-READ-', str(facts))

    def test_scope_size_and_pending_changes(self):
        sftp = SparseSftp()
        facts, warnings, _ = run(sftp, DB, True)
        self.assertFalse(warnings)
        self.assertIn('QEMU 321', facts)
        self.assertNotIn('历史监控 VMID', facts)
        sftp.opened.clear()
        facts, warnings, _ = run(sftp, IMAGES, True)
        self.assertFalse(sftp.opened)
        self.assertEqual(list(facts), ['本地磁盘 321'])
        sftp.data[DB + '-wal'] = 'NO-READ-'
        facts, warnings, _ = run(sftp)
        self.assertTrue(warnings)
        self.assertNotIn('QEMU 虚拟机', facts)
        self.assertFalse(sftp.opened)
        del sftp.data[DB + '-wal']
        facts, warnings, t = run(sftp, budget=125)
        self.assertTrue(warnings)
        self.assertLessEqual(t.bytes, 125)
        self.assertNotIn('QEMU 虚拟机', facts)
        sftp.blob = sftp.blob[:625]
        facts, warnings, _ = run(sftp)
        self.assertTrue(warnings)
        self.assertNotIn('QEMU 虚拟机', facts)


if __name__ == '__main__':
    unittest.main()
