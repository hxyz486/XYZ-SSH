"""Exercise the full connection-time read path on a synthetic SFTP tree."""
from pathlib import Path
import socket
import struct
import sys
import threading
import time
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'site'),str(ROOT/'tests')]
from test_deployment_info import Memory
from engine import progress_sink
from remote import Cancelled, MIB, RemoteReader, SftpTree

PG='/var/opt/gitlab/postgresql/data'
BASE=PG+'/base/16390/'
MYSQL='/www/server/data/demo/'
SITE='/var/www/demo/package.json'


def page(payload):
    """One standard 8 KiB heap page with a single valid tuple."""
    data=bytearray(8192)
    length=24+len(payload)
    pos=8192-length
    struct.pack_into('<HHHH',data,12,28,pos,8192,8196)
    struct.pack_into('<I',data,24,pos | (1<<15) | (length<<17))
    data[pos+22]=24
    data[pos+24:]=payload
    return bytes(data)


def postgres():
    rel=bytearray(118)
    struct.pack_into('<I6s',rel,0,23456,b'orders')
    struct.pack_into('<I',rel,68,2200)
    struct.pack_into('<I',rel,88,45678)
    rel[115]=ord('r')
    col=bytearray(82)
    struct.pack_into('<I3s',col,0,23456,b'qty')
    struct.pack_into('<h',col,78,1)
    return {PG+'/PG_VERSION':b'14\n',BASE+'1259':page(rel),BASE+'1249':page(col),
            BASE+'45678':page(b'ordinary data'),SITE:b'{"dependencies":{"vue":"3.0.0"}}'}


class AutoDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.fs=Memory()
        self.fs.data=postgres()
        self.addCleanup(progress_sink.reset,progress_sink.set(lambda _:None))

    def read(self,deep=False,scope='/'):
        self.fs.opened.clear()
        tree=SftpTree(self.fs,threading.Event(),deep,scope)
        with patch.object(socket.socket,'connect',side_effect=AssertionError('offline')):
            report=RemoteReader(tree,'synthetic',deep).run()
        self.assertEqual(report['warnings'],[])
        self.assertLessEqual(report['readBytes'],(192 if deep else 10)*MIB)
        self.assertEqual(sum(stage['readBytes'] for stage in report['collection']['stages']),
                         report['readBytes'])
        self.assertTrue(all(tree.allowed(p) for p in self.fs.opened))
        if scope=='/':
            self.assertTrue(any(i['title']=='Vue' for i in report['items']))
        return report['databases']

    def test_quick_streams_only_catalog_pages_then_deep_reads_columns_and_counts(self):
        # An ordinary single download in quick mode is limited to 2 MiB.
        self.fs.data[BASE+'1259']=bytes(2*MIB)+self.fs.data[BASE+'1259']
        source,=self.read()
        self.assertEqual(source['path'],BASE.rstrip('/'))
        self.assertEqual(source['engine'],'PostgreSQL 14')
        row,=source['tables']
        self.assertEqual((row['name'],row['cols'],row['rows']),('orders',[],None))
        self.assertNotIn(BASE+'1249',self.fs.opened)
        self.assertNotIn(BASE+'45678',self.fs.opened)
        for scope in ('/',PG):
            source,=self.read(True,scope)
            row,=source['tables']
            self.assertEqual((row['name'],row['cols'],row['rows']),('orders',['qty'],1))
            self.assertNotIn('ordinary data',str(source))
            self.assertEqual(row['preview'],[])

    def test_large_catalog_or_unsupported_version_do_not_interrupt_application_analysis(self):
        self.fs.data[BASE+'1259']=bytes(3*MIB+8192)
        source,=self.read()
        self.assertEqual(source['tables'],[])
        self.assertIn('超过',source['note'])
        self.assertNotIn(BASE+'1259',self.fs.opened)
        self.fs.data[PG+'/PG_VERSION']=b'15\n'
        source,=self.read(True)
        self.assertEqual(source['engine'],'PostgreSQL 15')
        self.assertIn('仅支持',source['note'])
        self.assertNotIn(BASE+'1259',self.fs.opened)

    def test_quick_web_files_only_index_small_configured_project_data(self):
        self.fs.data.update({
            '/etc/nginx/conf.d/shop.conf':b'server { listen 80; server_name shop.test; root /var/www/shop/public; }',
            '/var/www/shop/public/index.html':b'<p>Fixture</p>',
            '/var/www/shop/catalog.sql':b"CREATE TABLE goods (id int);\nINSERT   INTO goods VALUES (1),(2);",
            '/var/www/shop/customer.sql':b"CREATE TABLE people (id int);",
            '/var/www/shop/secret.sql':b"unsupported",
            '/var/www/shop_old/list.sql':b"CREATE TABLE other (id int);",
        })
        found={d['name']:d for d in self.read()}
        self.assertEqual(found['catalog.sql']['tables'][0]['rows'],2)
        self.assertEqual(found['customer.sql']['tables'][0]['rows'],0)
        self.assertNotIn('/var/www/shop_old/list.sql',self.fs.opened)
        self.assertNotIn('/var/www/shop/secret.sql',self.fs.opened)

    def test_bad_catalog_and_damaged_heap_preserve_good_schema(self):
        self.fs.data[PG+'/base/16389/1259']=b'truncated'
        self.fs.data[BASE+'45678']=b'truncated'
        good,bad=self.read(True)
        self.assertIn('pg_class',bad['note'])
        row,=good['tables']
        self.assertEqual(row['cols'],['qty'])
        self.assertIsNone(row['rows'])
        self.assertIn('页格式',row['note'])
        del self.fs.data[BASE+'1249']
        good,bad=self.read(True)
        self.assertIn('字段目录不可用',good['note'])
        self.assertEqual(good['tables'][0]['name'],'orders')

    def test_docker_volume_root_is_a_cluster_not_a_list_of_databases(self):
        volume='/data/demo'
        self.fs.data={path.replace(PG,volume):data for path,data in self.fs.data.items()}
        self.fs.data['/var/lib/docker/containers/demo/config.v2.json']=(
            b'{"Config":{"Image":"postgres:14"},"MountPoints":'
            b'{"/var/lib/postgresql/data":{"Source":"/data/demo"}}}')
        source,=self.read(True)
        self.assertEqual(source['path'],volume+'/base/16390')
        self.assertEqual(source['tables'][0]['rows'],1)

    def test_time_reserve_preserves_catalog_and_later_application_checks(self):
        tree=SftpTree(self.fs,threading.Event(),True)
        tree.deadline=time.monotonic()+30
        report=RemoteReader(tree,'synthetic',True).run()
        source,=report['databases']
        row,=source['tables']
        self.assertEqual((row['name'],row['cols'],row['rows']),('orders',['qty'],None))
        self.assertNotIn(BASE+'45678',self.fs.opened)
        self.assertIn('上限',source['note'])
        self.assertTrue(any(i['title']=='Vue' for i in report['items']))

    def test_innodb_only_counts_in_deep_mode_and_keeps_the_site(self):
        leaf=bytearray(16384)
        leaf[4:8]=(3).to_bytes(4,'big')
        leaf[8:16]=b'\xff'*8
        for at,v in [(24,0x45bf),(42,0x8001),(54,1),(97,29),(126,65520)]:
            leaf[at:at+2]=v.to_bytes(2,'big')
        path=MYSQL+'@8ba2@5355'
        self.fs.data={SITE:self.fs.data[SITE],path+'.ibd':bytes(3*16384)+leaf,
                      path+'.frm':b'\xffqty\xff'}
        source,=self.read()
        self.assertEqual(source['tables'][0]['name'],'订单')
        self.assertIsNone(source['tables'][0]['rows'])
        self.assertNotIn(path+'.ibd',self.fs.opened)
        source,=self.read(True)
        row,=source['tables']
        self.assertEqual((row['name'],row['cols'],row['rows']),('订单',['qty'],1))
        self.assertEqual(self.fs.opened.count(path+'.ibd'),1)

    def test_cancellation_still_propagates(self):
        stop=threading.Event()
        reader=RemoteReader(SftpTree(self.fs,stop,True),'synthetic',True)
        stop.set()
        with self.assertRaises(Cancelled):
            reader.database_folder(PG)


if __name__=='__main__':
    unittest.main()
