"""Synthetic checks for on-demand local samples. No user data or credentials."""
from pathlib import Path
from types import SimpleNamespace
import struct
import sys
import threading
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'site'),str(ROOT/'tests')]
from physical_preview import Changed, dynamic_records, pg_row, sample, supported
from test_automatic_databases import BASE, page, postgres
from test_deployment_info import Memory
from remote import SftpTree


def fixture():
    data=postgres()
    rel=bytearray(118)
    struct.pack_into('<I6s',rel,0,23456,b'orders')
    struct.pack_into('<I',rel,68,2200)
    struct.pack_into('<I',rel,88,45678)
    rel[115]=ord('r')
    rel[116]=2
    def col(name,position,oid,width):
        column=bytearray(112)
        struct.pack_into('<I64sI',column,0,23456,name,oid)
        struct.pack_into('<hh',column,76,width,position)
        column[93]=ord('i')
        return page(column)
    data[BASE+'1259']=page(rel)
    data[BASE+'1249']=col(b'password',2,25,-1)+col(b'qty',1,23,4)
    row=bytearray(page(struct.pack('<i',42)+b'\x0b\xff\xff\xff\xff'))
    pos=struct.unpack_from('<I',row,24)[0]&32767
    row[pos+18]=2
    data[BASE+'45678']=bytes(row)
    return data


class PhysicalPreviewTests(unittest.TestCase):
    def setUp(self):
        fs=Memory()
        fs.data=fixture()
        self.tree=SftpTree(fs,threading.Event(),True,BASE.rstrip('/'))
        self.table=dict(name='orders',path=BASE+'45678',cols=[])
        self.db=dict(engine='PostgreSQL 14',path=BASE.rstrip('/'),tables=[self.table])

    def test_catalog_order_projection_digest(self):
        data=sample(self.tree,self.db,0)
        self.assertEqual(data['preview'],[dict(qty='42')])
        self.assertEqual(data['hiddenCols'],['password'])
        self.assertEqual(len(data['sourceSha256']),64)
        self.table['sourceSha256']='0'*64
        with self.assertRaises(Changed):
            sample(self.tree,self.db,0)

    def test_mismatches_and_protected_tables(self):
        self.assertFalse(supported(self.db,dict(self.table,name='sessions')))
        self.assertFalse(supported(self.db,dict(self.table,path='/elsewhere/45678')))
        self.assertFalse(supported(self.db,dict(self.table,rows=0)))
        self.table['name']='unrelated'
        with self.assertRaises(ValueError):
            sample(self.tree,self.db,0)

    def test_nulls_truncation_no_untyped_values(self):
        row=bytearray(28)
        row[18]=2
        row[20]=1
        row[22]=24
        row[23]=2
        row[24]=22
        columns=[('username',25,-1,4),('qty',23,4,4)]
        self.assertEqual(pg_row(row,columns),dict(username=None,qty=22))
        with self.assertRaises(ValueError):
            pg_row(row[:-1],columns)

    def test_fragment_links_must_match_boundaries(self):
        state=SimpleNamespace(options=1,blocks=2,deleted=0,rows=1)
        data=bytes.fromhex("05 0008 0003 0000000000000010")+b"abc"+bytes.fromhex("07 0005")+b"defgh"
        self.assertEqual(list(dynamic_records(self.tree,data,state)),[b'abcdefgh'])
        with self.assertRaises(ValueError):
            list(dynamic_records(self.tree,data[:12]+b'\x11'+data[13:],state))
