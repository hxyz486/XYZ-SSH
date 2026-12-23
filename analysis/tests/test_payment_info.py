"""Physical-table tests use synthetic data."""
from contextlib import ExitStack
from decimal import Decimal
import os
from pathlib import Path
import socket
import sys
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'site'), str(ROOT/'tests')]
from test_deployment_info import Memory
from remote import SftpTree, RemoteReader
from engine import progress_sink
from records import innodb
from myisam import header, columns, catalog
from payment_info import _active, _amount, _extract


def state(rows=1, deleted=1, size=28):
    data = bytearray(96)
    data[:4] = bytes.fromhex('fe fe 07 01')
    for at, v in [(4,1), (6,420), (8,176), (10,100), (12,196)]:
        data[at:at+2] = v.to_bytes(2,'big')
    for at, v in [(28,rows),(36,deleted),(44,rows+deleted),(60,1024),(68,size)]:
        data[at:at+8] = v.to_bytes(8,'big')
    return bytes(data)


class PaymentTests(unittest.TestCase):
    def setUp(self):
        self.fs = Memory()
        self.fs.data = {}
        self.tree = SftpTree(self.fs, threading.Event(), False)
        token = progress_sink.set(lambda _:None)
        self.addCleanup(progress_sink.reset, token)

    def test_index_only(self):
        root = '/var/lib/mysql/demo'
        self.fs.data = {root+'/alpha.MYI':state()+bytes(928),root+'/alpha.MYD':bytes(28),
                        root+'/orphan.MYI':state(),root+'/alpha.frm':b'not opened'}
        pack = catalog(self.tree, root, [512])
        self.assertEqual([(t['name'],t['rows']) for t in pack['tables']], [('alpha',1)])
        self.assertEqual(self.fs.opened,[root+'/alpha.MYI'])
        self.assertIsNone(catalog(self.tree,root,[0])['tables'][0]['rows'])
        for raw in (b'',state()[:70],state(900),state(size=29),bytes(96)):
            with self.assertRaises(ValueError):
                header(raw,1024,28)
        with self.assertRaises(ValueError):
            columns(b'\xfe\x01\x0a')

    def test_dynamic_blocks(self):
        ok = header(state(),1024,28)
        removed = b'\0\0\0\x14'+b'X'*16
        live = b'\x03\0\x03\x01abc\0'
        self.assertEqual(list(_active(self.tree, removed+live,ok)),[b'abc'])
        for damaged in (removed,live,live+live,removed+live[:-1],b'\x05'*28,b'\0'*28):
            with self.assertRaises(ValueError):
                list(_active(self.tree,damaged,ok))
        self.assertEqual(_amount(bytes.fromhex('80 00 00 00 0a 09 c4')),Decimal('10.2500'))
        with self.assertRaises(ValueError):
            _amount(bytes.fromhex('80 00 00 00 0a ff ff'))
        data=b'\x01\0\x03abc'
        self.assertEqual(_extract(data,[(0,1),(3,1),(8,5)],1,(0,)),{0:b'\0'})
        with self.assertRaises(ValueError):
            _extract(data[:-1],[(0,1),(3,1),(8,5)],1,(0,))

    def test_root_leaf_excludes_freed_pages(self):
        def leaf(pos):
            b=bytearray(16384)
            b[4:8]=pos.to_bytes(4,'big')
            b[8:16]=b'\xff'*8
            for at,v in [(24,0x45bf),(42,0x8001),(54,1),(97,29),(126,65520)]:
                b[at:at+2]=v.to_bytes(2,'big')
            return b
        path='/billing.ibd'
        self.fs.data[path]=bytes(3*16384)+leaf(3)+leaf(4)
        self.assertEqual(innodb(self.tree,path,[120000])['rows'],1)
        self.fs.data['/billing.frm']=b'out of scope'
        scoped=SftpTree(self.fs,threading.Event(),True,path)
        self.assertEqual(innodb(scoped,path,[120000])['rows'],1)
        self.assertNotIn('/billing.frm',self.fs.opened)

    def test_thinkphp_variants(self):
        self.fs.data={'/shop/ThinkPHP/ThinkPHP.php':b"<?php\nconst THINK_VERSION = '3.2.2';",
                      '/shop/core/ThinkPHP.php':b"// const THINK_VERSION = '9.9.9';",
                      '/shop/ThinkPHP/database.php':b'no-read'}
        tree=SftpTree(self.fs,threading.Event(),True,'/shop')
        r=RemoteReader(tree,'test',True).run()
        self.assertEqual([i['value'] for i in r['items'] if i['title']=='ThinkPHP'],['3.2.2'])
        self.assertNotIn('/shop/ThinkPHP/database.php',self.fs.opened)
