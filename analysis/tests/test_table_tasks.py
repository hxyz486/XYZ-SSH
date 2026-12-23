"""Ordinary synthetic data only. Exercise providers and IPC boundaries."""
import csv
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from contextlib import nullcontext

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'site'),str(ROOT/'tests')]
import bridge
from samples import stream_table
from table_tasks import card_summary, matcher, run, TaskError, write_table
from test_samples import Snapshot, synthetic_sqlite
from test_physical_preview import fixture, BASE
from test_deployment_info import Memory
from remote import Cancelled, SftpTree
from physical_preview import PhysicalView


def noop(*args):
    pass


class TableTasks(unittest.TestCase):
    def test_ordinary_sqlite_search_and_regex(self):
        db=dict(path="/demo.db",engine="SQLite",tables=[dict(name=name) for name in ("people","empty","auth_only","sessions")])
        snap=Snapshot(synthetic_sqlite())
        snap.path=db["path"]
        def search(**kw):
            return run(dict(action="search",index=0,**kw),db["tables"],
                       lambda i:stream_table(snap,db,i,noop),noop,noop)
        hit=search(query="TESt-103",allTables=True)
        self.assertEqual((hit["skipped"],hit["empty"],hit["scanned"],hit["count"]),(2,[1],103,1))
        self.assertEqual(hit["hits"],[dict(index=0,position=103,column="username",text="test-103")])
        self.assertEqual(search(query="never-display")["count"],0)
        self.assertEqual(search(query="^[a-z]+-10[1-3]$")["count"],0)
        self.assertEqual(search(query="^[a-z]+-10[1-3]$",regex=True)["count"],3)
        self.assertEqual(search(query="测试用户")["count"],103)
        for invalid in (" ",None,"("*4,"z"*321):
            with self.assertRaises(TaskError):
                search(query=invalid,regex=True)

    def test_sql_dump_stream(self):
        snap=Snapshot(b"CREATE TABLE goods (id int, label text);\nINSERT   INTO goods VALUES "+
                      b",".join(f"({i},'piece-{i}')".encode() for i in range(103))+b";")
        snap.path="/a.sql"
        db=dict(path=snap.path,engine="SQL 备份",tables=[dict(name="goods")])
        result=list(stream_table(snap,db,0,noop))
        self.assertEqual(result[0],["id","label"])
        self.assertEqual(result[103]["label"],"piece-102")
        self.assertEqual(snap.reads,1)

    def test_search_windows_and_failure_rollback(self):
        def source(i):
            yield ["id"]
            for n in range(221):
                yield {"id":str(n)}
            if i:
                raise ValueError()
        tables=[dict(name="first"),dict(name="damaged")]
        request=dict(action="search",allTables=True,query=".",regex=True,offset=200)
        answer=run(request,tables,source,noop,noop)
        self.assertEqual((answer["count"],answer["scanned"],answer["skippedIndices"]),(221,221,[1]))
        self.assertEqual(len(answer["hits"]),21)
        self.assertEqual(answer["hits"][0]["position"],201)
        with self.assertRaises(TaskError):
            run(dict(request,index=1,allTables=False),tables,source,noop,noop)
        with self.assertRaisesRegex(TaskError,"超时"):
            matcher(dict(query="(a+)+$",regex=True))("a"*16000+"!")

    def test_streamed_export_no_overwrite_or_partial_files(self):
        def rows():
            yield ["id","label"]
            for i in range(121):
                yield {"id":str(i),"label":None if i==0 else "=1+2" if i==1 else '语句,"\n第二行'}
        with tempfile.TemporaryDirectory() as directory:
            base=Path(directory)
            dest=base/"demo.csv"
            result=write_table(dest,rows(),noop,noop)
            self.assertEqual(result["count"],121)
            with dest.open(encoding="utf-8-sig",newline="") as f:
                data=list(csv.DictReader(f))
            self.assertEqual((len(data),data[1]["label"],data[120]["id"]),(121,"'=1+2","120"))
            with self.assertRaises(TaskError):
                write_table(dest,rows(),noop,noop)
            out=base/"demo.json"
            write_table(out,rows(),noop,noop,matcher(dict(query="^1[12]0$",regex=True)))
            self.assertEqual([r["id"] for r in json.loads(out.read_text("utf8"))],["110","120"])
            def cancel(*args):raise Cancelled()
            with self.assertRaises(Cancelled):
                write_table(base/"cancel.csv",rows(),noop,cancel)
            def broken():
                yield from rows()
                raise OSError("source")
            with self.assertRaises(OSError):
                write_table(base/"broken.json",broken(),noop,noop)
            self.assertEqual(set(base.iterdir()),{dest,out})

    def test_cards_project_business_fields(self):
        page=dict(preview=[dict(username="sample",is_admin=False,role_id=0,enabled="yes",
                                password="must-not-appear",access_token="must-not-appear",
                                phone="must-not-appear")]*15,more=True)
        result=card_summary(4,page)
        self.assertEqual(result["rows"][0],dict(name="sample",admin="is_admin=False",
                         role="role_id=0",state="enabled=yes"))
        self.assertTrue(result["more"])
        self.assertEqual(len(result["rows"]),10)
        self.assertNotIn("must-not-appear",str(result))

    def test_physical_multi_page_and_bad_digest(self):
        fs=Memory()
        fs.data=fixture()
        fs.data[BASE+'45678']*=103
        db=dict(engine="PostgreSQL 14",name="shop",path=BASE.rstrip('/'),
                tables=[dict(name="orders",path=BASE+"45678",cols=[])])
        view=PhysicalView(SftpTree(fs,threading.Event(),True,db['path']),db,0)
        self.assertTrue(view.page(1,noop)["more"])
        last=view.page(2,noop)
        self.assertEqual((last["totalRows"],len(last["preview"]),last["maxPages"]),(103,3,3))
        ctx=bridge.Context(dict(id=1,shell='ssh',profile={}))
        ctx.active=True
        report=dict(databases=[db],root=db['path'],mode='deep',sites=[])
        ctx.remember(report)
        events=[]
        ctx.send=lambda kind,**event:events.append((kind,event))
        with patch.object(bridge,"_sftp_session",lambda _:nullcontext(fs)),patch.object(bridge,"background",lambda fn,*args:fn(*args)):
            request=dict(requestId=100,index=0,page=1,resultId=report["resultId"],source=0,digest="0"*64)
            ctx.file_page(request)
            self.assertEqual(events[-1][0],"dbFileError")
            ctx.table_work(dict(request,action="search",query="42",digest=view.digest))
            self.assertEqual(events[-1][1]["result"]["count"],103)
            self.assertEqual(events[-1][1]["result"]["hits"][-1]["digest"],view.digest)

    def test_cancelled_jobs_are_isolated(self):
        ctx=bridge.Context(dict(id=1,shell="ssh",profile={}))
        ctx.active=True
        db=dict(engine="SQLite",name="shop",sourceSha256="a"*64,path="/shop.db",
                tables=[dict(name="orders",cols=["id"])])
        report=dict(databases=[db],root="/",mode="deep",sites=[])
        ctx.remember(report)
        messages=[];pending=[]
        ctx.send=lambda kind,**event:messages.append((kind,event))
        req=dict(requestId=101,index=0,resultId=report["resultId"],source=0,action="search",query="piece")
        with patch.object(bridge,"background",lambda fn,*args:pending.append(fn)):
            ctx.table_work(req)
            ctx.table_work(dict(req,requestId=102))
            self.assertEqual(messages[-1][1]["requestId"],102)
            ctx.stop_work(102)
            self.assertFalse(ctx.db_work.stop.is_set())
            ctx.stop_work(101)
            pending[0]()
        self.assertIsNone(ctx.db_work)
        self.assertEqual(messages[-1][0],"dbWorkError")
        self.assertIn("取消",messages[-1][1]["message"])
