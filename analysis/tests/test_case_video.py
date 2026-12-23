"""Read-only video-correlation regressions using synthetic workbench evidence."""
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from case_video import enrich_video


ENGINE = '/opt/vsynth/engine'
WORKER = ENGINE + '/stock_worker'
DB = WORKER + '/workbench.db'
SERVER = WORKER + '/server.py'
WEB = '/var/www/wh-promo/promo.mp4'
FIRST = ENGINE + '/output/stock/export_414.mp4'
SECOND = ENGINE + '/output/stock/export_415.mp4'
A = b'first comparable file'
B = b'other independent material'
SHA = lambda data: hashlib.sha256(data).hexdigest()


class Fixture:
    def __init__(self, scope='/', no_get=False, late_login=False, duplicate=False):
        self.scope = scope
        self.files = {
            FIRST: A, SECOND: B, WEB: A,
            SERVER: (b"raise AssertionError('never execute this file')\n"
                     b"return {'url_path':'/files/'+handle}\n"
                     b"ThreadingHTTPServer(('127.0.0.1',9137),View).serve_forever()\n"),
        }
        self.reads = []
        con = sqlite3.connect(':memory:')
        try:
            con.executescript("""
            CREATE TABLE users(login TEXT, password_hash TEXT);
            CREATE TABLE audit(actor TEXT, kind TEXT, at TEXT, data TEXT);
            CREATE TABLE runs(run_id TEXT, submitter TEXT, status TEXT, output_path TEXT,
                              sha256 TEXT, bytes INTEGER, started_at TEXT);
            CREATE TABLE shares(run_id TEXT,share_id TEXT);
            CREATE TABLE downloads(share_id TEXT,at TEXT,method TEXT,status INTEGER,
                                   completed INTEGER,bytes_sent INTEGER,sha256 TEXT);
            """)
            for i, path in enumerate((FIRST, SECOND), 1):
                data = self.files[path]
                digest = SHA(data)
                actor = f'operator_{i}'
                handle = f'never-print-share-{i}'
                con.execute('INSERT INTO users VALUES (?,?)', (actor, 'never-print-hash'))
                stamp = '2025-06-06T06:07:00Z' if late_login else '2025-06-06T05:07:00Z'
                con.execute('INSERT INTO audit VALUES (?,?,?,?)', (actor, 'login', stamp, 'never-print-data'))
                con.execute('INSERT INTO runs VALUES (?,?,?,?,?,?,?)',
                            (str(i), actor, 'completed', path, digest, len(data), '2025-06-06T06:00:00Z'))
                con.execute('INSERT INTO shares VALUES (?,?)', (str(i), handle))
                events = [
                    ('01', 'HEAD', 200, 0, 0, digest),
                    ('02', 'GET', 200, 0, len(data), digest),
                    ('03', 'GET', 206, 1, len(data) - 1, digest),
                    ('04', 'GET', 200, 1, len(data), '0' * 64),
                ]
                if not no_get:
                    events.extend([('17' if i == 1 else '06', 'GET', 200, 1, len(data), digest),
                                   ('19', 'GET', 200, 1, len(data), digest)])
                for second, method, status, completed, size, sha in events:
                    con.execute('INSERT INTO downloads VALUES (?,?,?,?,?,?,?)',
                                (handle, f'2025-06-06T18:09:{second}.982Z', method, status, completed, size, sha))
            if duplicate:
                con.execute("INSERT INTO runs SELECT * FROM runs WHERE run_id='1'")
            con.commit()
            self.files[DB] = con.serialize()
        finally:
            con.close()

    def allowed(self, p):
        return self.scope == '/' or p == self.scope or p.startswith(self.scope + '/')

    def exists(self, p):
        assert self.allowed(p), 'metadata request outside scope'
        return p in self.files

    def size(self, p):
        assert self.allowed(p)
        return len(self.files[p])

    def read(self, p, n):
        assert self.allowed(p)
        self.reads.append(p)
        return self.files[p][:n]


def answers(tree, **fields):
    report = enrich_video(tree, fields)
    questions = report['questions']
    assert 'never-print' not in json.dumps(questions)
    assert len(questions) == 4
    assert all(set(row) == {'q', 'a', 'method', 'path'} for row in questions)
    return [row['a'] for row in questions]


class VideoTests(unittest.TestCase):
    def test_candidate_time_and_account(self):
        data = answers(Fixture())
        self.assertEqual('export_414.mp4', data[0])
        self.assertIn('operator_1', data[1])
        self.assertNotIn('operator_2', str(data))
        self.assertEqual(data[2], 'HTTP · /files/{分享标识} · 9137')
        self.assertIn('2025-06-07 02:09:17', data[3])

    def test_deployed_file_drives_selection(self):
        tree = Fixture()
        tree.files[WEB]=B
        data = answers(tree)
        self.assertEqual(data[0], 'export_415.mp4')
        self.assertEqual(data[1], 'operator_2')
        self.assertEqual(data[3], '2025-06-07 02:09:06')
        self.assertIn(WEB, tree.reads)

    def test_scope_is_enforced(self):
        tree = Fixture(scope=ENGINE)
        data = answers(tree)
        self.assertEqual(data[0], '未确认')
        self.assertEqual(data[1], '未确认')
        self.assertEqual(data[3], '未确认')
        self.assertNotIn(WEB, tree.reads)
        self.assertFalse(enrich_video(Fixture('/var/www'), {}).get('questions'))

    def test_reject_false_matches(self):
        tree = Fixture()
        tree.files[FIRST] = b'x' * len(A)
        for data in (answers(tree), answers(Fixture(duplicate=True))):
            self.assertEqual(data[0], '未确认')
            self.assertEqual(data[1], '未确认')
            self.assertEqual(data[3], '未确认')

    def test_require_get_and_login(self):
        self.assertEqual(answers(Fixture(no_get=True))[3], '未确认')
        self.assertEqual(answers(Fixture(late_login=True))[1], '未确认')

    def test_quick_route_only(self):
        tree=Fixture()
        report=enrich_video(tree, {'mode':'quick'})
        self.assertIn('9137',report['questions'][2]['a'])
        self.assertNotIn(DB,tree.reads)
        self.assertNotIn(WEB,tree.reads)

    def test_route_only_and_idempotent(self):
        tree = Fixture()
        del tree.files[DB]
        report = enrich_video(tree, {})
        enrich_video(tree, report)
        self.assertEqual(len(report['questions']), 4)
        self.assertIn('9137', report['questions'][2]['a'])
        self.assertEqual(report['questions'][0]['a'], '未确认')

    def test_limits_cannot_turn_size_only_into_proof(self):
        tree = Fixture()
        original = tree.size
        tree.maxfile = 1024 * 1024
        tree.size = lambda p: 2 * tree.maxfile if p == WEB else original(p)
        self.assertEqual(answers(tree)[0], '未确认')
        self.assertNotIn(WEB, tree.reads)


if __name__ == '__main__':
    unittest.main()
