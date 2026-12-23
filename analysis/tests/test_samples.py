"""Synthetic tests for file previews."""
from __future__ import annotations

import gzip
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from samples import FILE_LIMIT, page_file
from visibility import protected_column, protected_table


class Snapshot:
    def __init__(self, data):
        self.reads = 0
        self.stop = threading.Event()
        self.set_data(data)

    def set_data(self, data):
        self.data = data
        self.sourceSha256 = hashlib.sha256(data).hexdigest()

    def size(self, path):
        return len(self.data)

    def read(self, path, length):
        return self.data[:length]

    def open(self, path):
        self.reads += 1
        return io.BytesIO(self.data)

    def check(self):
        if self.stop.is_set():
            raise InterruptedError('cancelled')


def report(name='people', path='/demo.sql'):
    return dict(path=path, engine='SQLite' if path.endswith('.db') else 'SQL 备份',
                tables=[dict(name=name, cols=['stale', 'wrong'], rows=0)])


def select(tree, page=0, name='people', path='/demo.sql'):
    return page_file(tree, path, report(name, path), 0, page)


def synthetic_sqlite():
    connection = sqlite3.connect(':memory:')
    try:
        connection.execute("""CREATE TABLE people(
            id INTEGER PRIMARY KEY, username TEXT, 姓名 TEXT, phone TEXT, ip TEXT,
            address TEXT, password_hash TEXT, accessToken TEXT, private_key TEXT,
            note TEXT, content BLOB, derived TEXT AS (password_hash)
        )""")
        connection.executemany(
            'INSERT INTO people VALUES (?,?,?,?,?,?,?,?,?,?,?)',
            [(i, f'test-{i}', '测试用户', '00000000000', '192.0.2.5', '测试地址',
              'never-display', 'never-display', 'never-display',
              'x ' * 700 if i == 1 else 'token=never-display', b'\x00\x01') for i in range(1, 104)]
        )
        connection.execute('CREATE VIEW copy AS SELECT password_hash AS note FROM people')
        connection.execute('CREATE TABLE empty(id INTEGER)')
        connection.execute('CREATE TABLE auth_only(password TEXT)')
        connection.commit()
        return connection.serialize()
    finally:
        connection.close()


def synthetic_dump():
    pieces = [
        '-- synthetic fixture',
        '/*!40101 SET NAMES utf8 */;',
        'CREATE TABLE people (id BIGINT, username VARCHAR(80), password TEXT, '
        'addr TEXT, amount DECIMAL(9,2), PRIMARY KEY (id));',
        '/*!40000 ALTER TABLE people DISABLE KEYS */;',
    ]
    for start, end in ((1, 38), (38, 102), (102, 104)):
        pieces.append('INSERT INTO people VALUES ' + ',\n'.join(
            f"({i},'demo-{i}','never-display','city, (east); room ''A''',{i}.50)" for i in range(start, end)
        ) + ';')
    pieces.append('/*!40000 ALTER TABLE people ENABLE KEYS */;')
    return '\n'.join(pieces).encode()


class SampleTests(unittest.TestCase):
    def test_schema_only_mysqldump(self):
        header = (b'CREATE DATABASE /*!32312 IF NOT EXISTS*/test_db /*!40100 DEFAULT CHARACTER SET utf8 */;'
                  b'USE test_db;DROP TABLE IF EXISTS people;CREATE TABLE people (id INT, password TEXT);')
        page = select(Snapshot(header))
        self.assertEqual((page['cols'], page['preview']), (['id'], []))
        self.assertIn('0 ', page['note'])
        self.assertEqual(select(Snapshot(header+b'USE other;'))['cols'], [])
        self.assertEqual(select(Snapshot(header.replace(b'IF NOT EXISTS',b'DROP TABLE people')))['cols'], [])

    def test_sqlite_real_projection_and_paging(self):
        tree = Snapshot(synthetic_sqlite())
        for number, size in enumerate((50, 50, 3, 0)):
            result = select(tree, number, path='/demo.db')
            self.assertEqual(result['more'], number < 2)
            self.assertEqual(result['maxPages'], 3)
            self.assertEqual(len(result['preview']), size)
            self.assertNotIn('never-display', json.dumps(result))
            self.assertIn('WAL', result['note'])
            self.assertEqual(set(result['hiddenCols']), {'password_hash', 'accessToken', 'private_key'})
            self.assertNotIn('derived', result['cols'])
            if size:
                first = result['preview'][0]
                self.assertEqual(first['username'], f'test-{1 + 50 * number}')
                self.assertEqual(first['姓名'], '测试用户')
                self.assertEqual(first['phone'], '00000000000')
                self.assertEqual(first['ip'], '192.0.2.5')
                self.assertEqual(first['address'], '测试地址')
                self.assertIn('二进制', first['content'])
                self.assertEqual(first['note'], 'x '*700 if number==0 else '已遮蔽')

    def test_sqlite_snapshot_and_invalid_targets(self):
        blob = synthetic_sqlite()
        tree = Snapshot(blob[:18] + b'\x02\x02' + blob[20:])
        self.assertEqual(len(select(tree, path='/demo.db')['preview']), 50)
        self.assertEqual(tree.data[18:20], b'\x02\x02')
        for name in ('copy', 'sqlite_schema', 'auth_only', 'empty', 'people" UNION SELECT 1 --'):
            result = select(tree, name=name, path='/demo.db')
            self.assertFalse(result['preview'])
            self.assertFalse(result['more'])
            self.assertEqual(result['maxPages'], 0)

    def test_compressed_and_plain_sql_paging(self):
        raw = synthetic_dump()
        for name, data in (('/demo.sql', raw), ('/demo.sql.gz', gzip.compress(raw))):
            tree = Snapshot(data)
            with patch('samples.sqlite3.connect', side_effect=AssertionError('never execute SQL')):
                for page, length in ((2, 3), (0, 50), (1, 50), (3, 0)):
                    result = select(tree, page, path=name)
                    self.assertEqual(len(result['preview']), length)
                    self.assertEqual(result['maxPages'], 3)
                    self.assertEqual(result['more'], page < 2)
                    self.assertEqual(result['hiddenCols'], ['password'])
                    self.assertNotIn('never-display', str(result))
                    if length:
                        first = result['preview'][0]
                        self.assertEqual(first['username'], f'demo-{1 + 50 * page}')
                        self.assertEqual(first['addr'], "city, (east); room 'A'")
            self.assertEqual(tree.reads, 1)

    def test_explicit_mapping_escaping_and_reordered_columns(self):
        tree = Snapshot(br"""
            INSERT INTO people (id, password, username) VALUES
                (1,'never-display','name\'s'),
                (2,'never-display','a; INSERT INTO people (name) VALUES (NULL);');
            REPLACE INTO people(username,id,password) VALUES ('abc',3,'never-display');
            INSERT IGNORE INTO people(id,username) VALUES (4,NULL);
        """)
        data = select(tree)
        self.assertEqual(data['cols'], ['id', 'username'])
        self.assertNotIn('never-display', str(data))
        self.assertEqual(data['preview'][0]['username'], "name's")
        self.assertEqual(data['preview'][2], {'id': '3', 'username': 'abc'})
        self.assertEqual(data['preview'][3], {'id': '4', 'username': None})

    def test_unsupported_dumps_do_not_return_partial_data(self):
        for raw in (
            b"INSERT INTO people VALUES (1,'never-display');",
            b"CREATE TABLE people(id INT, password TEXT);INSERT INTO people VALUES (1);",
            b"INSERT INTO people(id,id) VALUES (1,2);",
            b"INSERT INTO people(id) VALUES (1),(now());",
            b"INSERT INTO people(id) VALUES (1);ALTER TABLE people DROP id;",
            b"CREATE TABLE people(id INT);USE other;INSERT INTO people VALUES (1);",
            b"CREATE TABLE people(id INT) AS SELECT 1;INSERT INTO people VALUES (1);",
            b"INSERT INTO people(id) VALUES (1);INSERT INTO people VALUES (2);",
            b"CREATE TABLE people(id INT, password TEXT);INSERT INTO people VALUES (1,'never-display')",
            b"INSERT INTO people(id) VALUES (1);INSERT INTO people(password) VALUES ('never-display');",
            b"CREATE TABLE people(id INT);INSERT INTO people VALUES (1) ON DUPLICATE KEY UPDATE id=3;",
            b"/*!40101 SET SQL_MODE='NO_BACKSLASH_ESCAPES' */;INSERT INTO people(id) VALUES (1);"
        ):
            result = select(Snapshot(raw))
            self.assertFalse(result['preview'])
            self.assertFalse(result['more'])
            self.assertNotIn('never-display', str(result))
            self.assertTrue(result['note'])

    def test_does_not_decode_protected_literals(self):
        tree = Snapshot(b"INSERT INTO people (id,password,notes) VALUES (1,'\\q\xff','password=never-display');")
        result = select(tree)
        self.assertEqual(result['preview'], [{'id': '1', 'notes': '已遮蔽'}])

    def test_protected_tables_are_not_opened(self):
        tree = Snapshot(b'')
        for name in ('sessions', 'app_webconfig', 'access_tokens', 'credentials'):
            self.assertFalse(select(tree, name=name)['preview'])
        self.assertEqual(tree.reads, 0)

    def test_snapshot_digest_and_mutable_input(self):
        tree = Snapshot(b'INSERT INTO people (id) VALUES (1);')
        self.assertEqual(select(tree)['preview'][0]['id'], '1')
        tree.set_data(b'INSERT INTO people (id) VALUES (2);')
        self.assertEqual(select(tree)['preview'][0]['id'], '2')
        del tree.sourceSha256
        tree.data = b'INSERT INTO people (id) VALUES (3);'
        self.assertEqual(select(tree)['preview'][0]['id'], '3')
        self.assertEqual(tree.reads, 3)

    def test_invalid_input_and_limits(self):
        tree = Snapshot(synthetic_dump())
        for index, page in ((-1, 0), (True, 0), (1, 0), (0, -1), (0, True)):
            with self.assertRaises(ValueError):
                page_file(tree, '/demo.sql', report(), index, page)
        with self.assertRaises(ValueError):
            page_file(tree, '/other.sql', report(), 0, 0)
        with patch.object(tree, 'size', return_value=FILE_LIMIT + 1):
            with self.assertRaises(ValueError):
                select(tree)
        with patch('samples.FILE_LIMIT', 128):
            self.assertFalse(select(Snapshot(gzip.compress(b' ' * 1024)), path='/demo.sql.gz')['preview'])
        self.assertFalse(select(Snapshot(b'broken'), path='/demo.db')['preview'])
        self.assertFalse(select(Snapshot(b'broken'), path='/demo.sql.gz')['preview'])
        tree.stop.set()
        with self.assertRaises(InterruptedError):
            select(tree)


if __name__ == '__main__':
    unittest.main()
