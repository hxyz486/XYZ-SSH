"""Read-only, synthetic checks."""
from __future__ import annotations

import gzip
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import posixpath as pp
import sys
import threading
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent/'site'), str(HERE)]
import case_contacts as c

DUMP = c.BACKUPS + '/' + c.DB + '_20241130_110101.sql.gz'
LOOKUP = '13900000000'
STAMP = 1704067200
SYNTHETIC = """-- synthetic fixture
CREATE TABLE app_admin (
 id int,
 name varchar(20),
 nickname varchar(20),
 password varchar(255),
 create_time int,
 PRIMARY KEY (id)
);
INSERT INTO app_admin VALUES (2,'last','tester','not-for-output',1704067201),
(1,'first','another','not-for-output',1704067199);
INSERT INTO app_admin_menu (controller,function,name,id) VALUES
('common','login','管理员登录',86),('common','other','其他',77);
INSERT INTO app_admin_log (admin_id,admin_menu_id) VALUES (1,77),(1,77),(1,77),(2,86),(1,86),(2,86);
CREATE TABLE app_mobile (userid varchar(22),username varchar(255),umobile varchar(255),addtime int);
INSERT INTO app_mobile VALUES ('3','许总','138 0000 0001',1704067200),
('2','许总','138 0000 0002',1704067199),
('3','许总助理','138 0000 0003',0);
INSERT INTO app_user (code,ip,name,login_time,id) VALUES
('not-for-output','192.0.2.5','13900000000',1704067199,2),
('not-for-output','192.0.2.6','13900000000',1704067200,3);
-- Dump completed on 2024-11-30 11:01:02
"""
UPLOAD = (b'192.0.2.6 - - [01/Jan/2024:08:00:00 +0800] "POST /api/uploads/api HTTP/1.1" '
          b'200 55 "-" "Mozilla/5.0 (Linux; Android 12; Example-01 Build/Example; wv)"\n')


class Tree:
    def __init__(self, files=None, scope='/'):
        self.data = files or {}
        self.scope = scope
        self.bytes = 0
        self.limit = 192*c.MIB
        self.maxfile = 96*c.MIB
        self.opened = []

    def check(self):
        pass

    def allowed(self, path):
        return self.scope == '/' or self.scope == path or path.startswith(self.scope + '/')

    def exists(self, path):
        assert self.allowed(path)
        return path in self.data or any(pp.dirname(p) == path for p in self.data)

    def files(self, root):
        assert self.allowed(root)
        return (p for p in self.data if pp.dirname(p) == root)

    def size(self, path):
        assert self.allowed(path)
        return len(self.data[path])

    def read(self, path, cap):
        assert self.allowed(path)
        chunk = self.data[path][:cap]
        assert len(chunk) <= self.maxfile and self.bytes+len(chunk) <= self.limit
        self.opened.append(path)
        self.bytes += len(chunk)
        return chunk

    def open(self, path):
        return io.BytesIO(self.read(path, self.size(path)))


def rows(report):
    return {int(q['q'].split()[1]): q for q in report.get('questions', [])}


def run_tree(tree, report=None):
    with patch.object(c, 'CLUE', hashlib.sha256(LOOKUP.encode()).hexdigest()):
        return c.enrich_contacts(tree, report if report is not None else {'mode': 'deep'})


def _bytes(num, width=4):
    return num.to_bytes(width, 'big')


def _page(entries, number=0, index=1):
    page = bytearray(c.PAGE)
    page[4:8] = _bytes(number)
    page[24:26] = _bytes(0x45bf,2)
    page[42:44] = _bytes(0x8000,2)
    page[54:56] = _bytes(len(entries),2)
    page[66:74] = _bytes(index,8)
    previous = 99
    for ident, fields, stamp, removed, null in entries:
        off = 127 if null == 6 else previous + 240
        page[previous-2:previous] = _bytes(off-previous,2)
        page[off-5] = 32 if removed else 0
        page[off-6] = null
        for i, value in enumerate(fields):
            page[off-7-i] = len(value)
        page[off:off+4] = _bytes(ident)
        data = b''.join(fields) + _bytes(stamp ^ 0x80000000)
        page[off+17:off+17+len(data)] = data
        previous = off
    page[previous-2:previous] = _bytes((112-previous) % c.PAGE,2)
    return bytes(page)


def tables():
    records = {
        'app_user': [(3, (LOOKUP.encode(), b'192.0.2.6'), STAMP, False, 0),
                     (4, (LOOKUP.encode(), b'192.0.2.7'), STAMP+1, True, 0)],
        'app_mobile': [(1, (b'3',), STAMP+1, False, 6),
                       (2, (b'3', '许总'.encode(), b'138 0000 0001'), STAMP+1, False, 0),
                       (3, (b'3', '许总'.encode(), b'138 0000 0004'), STAMP+1, True, 0)],
    }
    files = {}
    for table, entries in records.items():
        path = c.BASE + '/' + table
        files[path+'.frm'] = b'\xff' + b'\xff'.join(c.SCHEMAS[table].encode().split()) + b'\xff'
        files[path+'.ibd'] = _page(entries) + _page(entries,1,2)
    return files


class ContactChecks(unittest.TestCase):
    def test_sql_gzip_reordered_columns_namesakes_and_timezone(self):
        tree = Tree({DUMP: gzip.compress(SYNTHETIC.encode()),
                     c.LOG: UPLOAD.replace(b'POST',b'HEAD') + UPLOAD.replace(b'200 55',b'403 55')
                     + UPLOAD.replace(b'08:00:00',b'08:00:01') + UPLOAD})
        report = run_tree(tree)
        data = rows(report)
        self.assertEqual(sorted(data), [17,18,19,20,21,22,24,25])
        self.assertEqual(data[17]['a'], 'first')
        self.assertEqual(data[18]['a'], '192.0.2.6')
        self.assertEqual(data[19]['a'], '备份 2 条')
        self.assertEqual(data[20]['a'], 'Example-01')
        self.assertIn('第 4 行', data[20]['method'])
        self.assertEqual(data[21]['a'], '13800000001')
        self.assertEqual(data[22]['a'], '2024-01-01 07:59:59（北京时间）')
        self.assertIn('排除 1 条', data[22]['method'])
        self.assertEqual(data[24]['a'], '备份 3 条')
        self.assertEqual(data[25]['a'], 'tester')
        self.assertIn('最高 2 次',data[25]['method'])
        self.assertEqual(data[24]['status'], '待复核')
        self.assertIn('2024-11-30 11:01:02', data[24]['method'])
        self.assertTrue(all(q['sensitive'] == (n in (17,18,20,21,25)) for n,q in data.items()))
        self.assertEqual(tree.opened.count(DUMP), 1)
        text = json.dumps(report, ensure_ascii=False)
        for token in ('not-for-output', LOOKUP, '13800000002', '13800000003', '邀请码'):
            self.assertNotIn(token, text)

    def test_active_physical_pages_not_secondary_or_delete_marked(self):
        files = {DUMP: gzip.compress(SYNTHETIC.encode()), c.LOG: UPLOAD, **tables()}
        tree = Tree(files)
        tab = {'name':'app_mobile', 'path':c.BASE+'/app_mobile.ibd', 'rows':None}
        report = run_tree(tree, {'databases':[{'engine':'InnoDB','tables':[tab]}]})
        data = rows(report)
        self.assertEqual(tab['rows'], 2)
        self.assertEqual(data[19]['a'], '1')
        self.assertEqual(data[24]['a'], '2')
        self.assertEqual(data[21]['a'], '13800000001')
        self.assertIn('备份有 3 条', data[24]['method'])
        self.assertEqual(data[24]['status'], '已核实')
        self.assertEqual(data[22]['a'], '2024-01-01 08:00:00（北京时间）')
        self.assertEqual(tree.opened.count(tab['path']), 1)

    def test_damaged_chain_and_unsupported_schema_do_not_disclose_contact(self):
        for extension in ('.frm','.ibd'):
            with self.subTest(extension=extension):
                files = tables()
                path = c.BASE + '/app_mobile' + extension
                if extension == '.frm':
                    files[path] = files[path].replace(b'username',b'another')
                else:
                    files[path] = files[path][:97]+b'\0\0'+files[path][99:]
                data = rows(run_tree(Tree(files)))
                self.assertNotEqual(data.get(21,{}).get('status'), '已核实')
                self.assertNotIn('13800000001',str(data))

    def test_ambiguity_keeps_contacts_and_models_unconfirmed(self):
        duplicated = SYNTHETIC.replace('许总助理','许总')
        data = rows(run_tree(Tree({DUMP:gzip.compress(duplicated.encode()), c.LOG:UPLOAD+UPLOAD})))
        for num in (20,21):
            self.assertEqual(data[num]['status'], '待复核')
            self.assertEqual(data[num]['a'], '未确认')
        tied = SYNTHETIC.replace('1704067199,2','1704067200,2')
        data = rows(run_tree(Tree({DUMP:gzip.compress(tied.encode()), c.LOG:UPLOAD})))
        self.assertEqual(data[18]['status'],'待复核')
        self.assertNotIn(20,data)
        self.assertNotIn(21,data)

    def test_no_partial_answers_from_unreadable_dumps(self):
        for raw in (gzip.compress(SYNTHETIC.encode())[:-8],
                    gzip.compress(SYNTHETIC.replace('1704067199,2','1+1,2').encode()),
                    gzip.compress(SYNTHETIC.replace('login_time,id','login_time,invalid').encode()),
                    gzip.compress(SYNTHETIC.replace('1704067199,2','1704067199,3').encode()),
                    gzip.compress(SYNTHETIC.encode()+b"DELETE FROM app_mobile;\n")):
            report = run_tree(Tree({DUMP:raw}))
            self.assertFalse(rows(report))
            self.assertTrue(report.get('warnings'))
            self.assertNotIn('not-for-output',str(report))

    def test_scope_and_total_limits(self):
        files = {DUMP:gzip.compress(SYNTHETIC.encode()),c.LOG:UPLOAD,**tables()}
        for scope in (c.BASE,DUMP,c.BACKUPS,'/unrelated'):
            tree = Tree(files,scope)
            data = rows(run_tree(tree))
            self.assertNotIn(c.LOG,tree.opened)
            if scope == '/unrelated':
                self.assertFalse(data)
                self.assertFalse(tree.opened)
            else:
                self.assertEqual(data[20]['status'],'待复核')
                self.assertEqual(data[19]['a'], '1' if scope==c.BASE else '备份 2 条')
        tree = Tree(files)
        tree.limit = 10
        self.assertFalse(rows(run_tree(tree)))
        self.assertFalse(tree.opened)
        quick = Tree(files)
        self.assertFalse(rows(run_tree(quick,{'mode':'quick'})))
        self.assertFalse(quick.opened)

    def test_ssh_stop_propagates(self):
        class Stop(BaseException):
            pass

        tree = Tree({DUMP:gzip.compress(SYNTHETIC.encode())})
        with patch.object(tree,'check',side_effect=Stop()):
            with self.assertRaises(Stop):
                run_tree(tree)


if __name__ == '__main__':
    unittest.main()
