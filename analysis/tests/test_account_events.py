"""No live accounts, database servers, user files or network needed."""
import json
from pathlib import Path
import sqlite3
import sys
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'site'), str(ROOT/'tests')]
from account_events import collect, GITLAB_AUDIT
from records import sqlite_summary, sql_summary
from remote import SftpTree, Cancelled
from samples import page_file
from server_info import finish_info
from test_deployment_info import Memory
from visibility import visible_value


def attempt(minute, person='demo', result='failed', zone='Z', **more):
    return dict(username=person, event_time=f'2026-03-11T13:{minute:02d}:00'+zone,
                action='login', result=result, **more)


def pack(rows, table='audit_events', path='/shop/data.db'):
    return dict(engine='SQLite', path=path, name='demo',
                tables=[dict(name=table, preview=rows, rows=None, cols=[])])


DDL = ('CREATE TABLE audit_events (username TEXT, event_time TEXT, action TEXT, '
       'result TEXT, details TEXT, password TEXT);')
SAMPLE = DDL + '\nINSERT INTO audit_events VALUES ' + ','.join(
    f"('demo','2026-03-11T13:0{i}:00Z','login','{result}','omit-detail','omit-secret')"
    for i, result in enumerate(('failed', 'failed', 'failed', 'success'))) + ';'


def fixture(path):
    if path.endswith('.sql'):
        return SAMPLE.encode()
    con = sqlite3.connect(':memory:')
    try:
        con.executescript(SAMPLE)
        return con.serialize()
    finally:
        con.close()


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.fs = Memory()
        self.fs.data = {}
        self.tree = SftpTree(self.fs, threading.Event(), True)

    def review(self, *dbs, **overrides):
        report = dict(basicInfo=[], mode='deep', databases=dbs)
        report.update(overrides)
        collect(self.tree, report)
        return report['basicInfo']

    def test_unordered_dedup_zone_and_scope(self):
        rows = [attempt(5, result='success'), attempt(2), attempt(0), attempt(0),
                dict(username='demo', event_type='user_login_failed', time='2026-03-11T21:01:00+08:00')]
        facts = self.review(pack(rows))
        self.assertEqual(len(facts), 1)
        x = facts[0]
        self.assertEqual((x['path'], x['category'], x['status'], x['sensitive']),
                         ('/shop/data.db', 'accountAudit', '待复核', True))
        self.assertEqual(x['title'], '多次登录失败后成功')
        self.assertIn('demo · 3 次失败', x['value'])
        self.assertIn('2026-03-11 21:05:00 UTC+8', x['value'])
        self.assertIn('audit_events', x['basis'])
        self.assertIn('5 分钟', x['basis'])
        self.assertFalse(self.review(pack(rows), mode='quick'))
        self.tree = SftpTree(self.fs, threading.Event(), True, '/elsewhere')
        self.assertFalse(self.review(pack(rows)))
        self.assertEqual(self.fs.opened, [])

    def test_do_not_join_or_infer_events(self):
        pair = [attempt(1), attempt(2)]
        self.assertFalse(self.review(pack(pair), pack([attempt(3)], path='/copy.db')))
        for extra in (attempt(2), attempt(7), attempt(3, person='other'), attempt(3, result='1'),
                      attempt(3, zone=''), attempt(3, zone='bad'), attempt(3, success=True),
                      dict(attempt(3), action='publish'), dict(attempt(3), action=None),
                      dict(username='demo', event_type='login', time='2026-03-11', result='failed')):
            with self.subTest(extra=extra):
                self.assertFalse(self.review(pack(pair+[extra])))
        for name in ('users', 'credentials', 'secret_audit_events', 'login_states', 'orders'):
            self.assertFalse(self.review(pack(pair+[attempt(3)], table=name)))
        for identity in ('token=omit', 'a'*40, '已遮蔽', None, 'unknown', '0', 'demo\nhidden'):
            self.assertFalse(self.review(pack([attempt(i, identity) for i in range(3)])))
        self.assertFalse(self.fs.opened)

    def test_sliding_window_success_resets_and_duplicate_times(self):
        rows = [attempt(i, zone='') for i in (0, 5, 6, 10)]
        x, = self.review(pack(rows))
        self.assertIn('原记录时区未知', x['value'])
        self.assertEqual(x['title'], '短时多次登录失败')
        self.assertFalse(self.review(pack(rows+[attempt(6, result='success', zone='')])))
        self.assertFalse(self.review(pack(rows+[attempt(7, result='success', zone='')])))
        epoch = [dict(event='sign_in', user_id=42, timestamp=1704067200000+i, is_success=False)
                 for i in range(3)]
        x, = self.review(pack(epoch))
        self.assertIn('user_id 42', x['value'])

    def test_structured_json_no_free_text_or_extra_log(self):
        rows = [dict(author_id=8, time=f'2026-03-11T13:0{i}:00Z', event_type='login_failed',
                     message='omit-detail', params={'password':'omit-secret'}) for i in range(3)]
        rows.append(dict(message='Failed Login: omit-detail', time=rows[0]['time'], author_id=8))
        raw = b'bad\n[]\n' + b'\n'.join(json.dumps(row).encode() for row in rows)
        self.fs.data = {GITLAB_AUDIT:raw, '/other.log':raw}
        self.assertFalse(self.review())
        self.assertFalse(self.fs.opened)
        x, = self.review(items=[dict(title='GitLab')])
        self.assertIn('author_id 8', x['value'])
        self.assertNotIn('omit-', str(x))
        self.assertEqual(self.fs.opened, [GITLAB_AUDIT])
        self.tree.stop.set()
        with self.assertRaises(Cancelled):
            self.review(items=[dict(title='GitLab')])

    def test_file_projection_and_summary(self):
        for path, summary in [('/demo.db', sqlite_summary), ('/demo.sql', sql_summary)]:
            with self.subTest(path=path):
                self.fs.data[path] = fixture(path)
                db = summary(self.tree, path)
                self.assertNotIn('demo ·', str(db))
                with patch('samples.visible_value', wraps=visible_value) as project:
                    report = dict(mode='deep', databases=[db])
                    collect(self.tree, report)
                    finish_info(report)
                    findings = [f for f in report['basicInfo'] if f.get('category') == 'accountAudit']
                    self.assertEqual(len(findings), 1)
                    self.assertEqual(findings[0]['title'], '多次登录失败后成功')
                    self.assertEqual({args.args[0] for args in project.call_args_list},
                                     {'username','event_time','action','result'})
                    self.assertNotIn('omit-', str(report))
                view = page_file(self.tree, path, db, 0, 0, projection={'username','password'})
                self.assertEqual(view['preview'], [{'username':'demo'}]*4)
                self.assertFalse(page_file(self.tree, path, db, 0, 0, projection=set())['preview'])
                self.assertIn('details', page_file(self.tree, path, db, 0, 0)['cols'])

    def test_changed_source_budget_and_unknown_origin(self):
        path = '/demo.sql'
        self.fs.data[path] = fixture(path)
        db = sql_summary(self.tree, path)
        old = self.tree.file_hashes[path]
        self.fs.data[path] = self.fs.data[path].replace(b'demo', b'abcd')
        self.assertFalse(self.review(db))
        self.assertEqual(self.tree.file_hashes[path], old)
        self.fs.opened.clear()
        self.tree.limit = self.tree.bytes+1
        self.assertFalse(self.review(db))
        self.tree.limit += 50000
        self.tree.file_hashes.clear()
        self.assertFalse(self.review(db))
        self.assertFalse(self.fs.opened)


if __name__ == '__main__':
    unittest.main()
