"""Synthetic checks for the SFTP-only question handlers."""
from pathlib import Path
import sqlite3
import struct
import sys
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from case_operations import LAYOUT, TARGET, login_counts, parse_log
from case_web import last_command, last_remote_root, panel_info
from case_history import device_aliases


def events(*items):
    result=bytearray(b'\xfebin')
    for kind,body in [(15,b'x'*90+b'\1'), *items]:
        n=len(body)+23
        raw=struct.pack('<IBIIIH',1,kind,3,n,len(result)+n,0)+body
        result.extend(raw+struct.pack('<I',zlib.crc32(raw)))
    return bytes(result)


def row(k, warehouse, day=14, qty=7):
    d=(((2026*13+11)*32+day)<<17)+(1<<39)
    return (b'\0'+struct.pack('<I',k)+b'\x03ABC'+bytes([len(warehouse)])+warehouse+
            struct.pack('<I',qty)+d.to_bytes(5,'big'))


prefix=b'\x42'+b'\0'*5+b'\1\0'
mapping=(19,prefix+TARGET+LAYOUT)
commit=(16,b'\x07'+b'\0'*7)


def changes(*image):
    return (31,prefix+b'\x02\0\x05\xff\xff'+b''.join(image))


class Binlog(unittest.TestCase):
    def test_only_requested_day_committed_transition(self):
        update=changes(row(12,b'WH2'),row(12,b'SELF'),
                       row(13,b'WH2',13),row(13,b'SELF',13),
                       row(14,b'SELF'),row(14,b'SELF',qty=9),
                       row(16,b'WH2'),row(16,b'WH4'))
        values=parse_log(events(mapping,update,(30,b'unrelated insert'),commit))
        self.assertEqual([(k,w) for k,w,_ in values],[(12,'WH2')])

    def test_unrelated_table_and_unknown_layout(self):
        update=changes(row(1,b'ABC'),row(1,b'SELF'))
        self.assertEqual(parse_log(events((19,prefix+b'not this table'),update,commit)),[])
        with self.assertRaises(ValueError):
            parse_log(events((19,prefix+TARGET+LAYOUT[:-2]),update,commit))

    def test_incomplete_commit_and_file_integrity(self):
        update=changes(row(1,b'ABC'),row(1,b'SELF'))
        info=events(mapping,update,commit)
        for broken in [events(mapping,update),info[:-1],info[:-4]+b'\0'*4,
                       events(mapping,changes(row(1,b'ABC'),row(2,b'SELF')),commit)]:
            with self.assertRaises(ValueError):
                parse_log(broken)


class Web(unittest.TestCase):
    def test_only_login_success_correct_zone(self):
        lines=[b'Nov '+when+b':43:00 lab sshd[501]: '+action+b' for u from 192.0.2.12 port 51201 ssh2'
               for when in (b'13 15',b'13 16',b'13 18',b'14 14',b'14 16',b'15 01')
               for action in (b'Accepted publickey',b'Failed password',b'Accepted password')]
        self.assertEqual(login_counts(b'\n'.join(lines)),(2,3))

    def test_commands_are_not_general_shell_text(self):
        self.assertEqual(last_command(b'pwd\nifconfig\n'),'ifconfig')
        for raw in (b'pwd\necho marker',b'pwd\nifconfig && echo marker',b'token=fixture',b''):
            self.assertIsNone(last_command(raw))

    def test_remote_login_must_be_complete(self):
        def session(ts,addr,user=b'root',kind=7):
            row=bytearray(384)
            struct.pack_into('<H',row,0,kind)
            struct.pack_into('<32s256s',row,44,user,addr)
            struct.pack_into('<i',row,340,ts)
            return bytes(row)
        raw=(session(252,b'192.0.2.4')+session(101,b'192.0.2.10')+session(500,b'127.0.0.1')+
             session(380,b'192.0.2.18',b'other')+session(302,b'192.0.2.5',kind=8))
        self.assertEqual(last_remote_root(raw),(252,'192.0.2.4'))
        self.assertIsNone(last_remote_root(raw[:-1]))

    def test_sqlite_projection(self):
        db=sqlite3.connect(':memory:')
        try:
            db.executescript("""CREATE TABLE users(username TEXT,password TEXT);
            INSERT INTO users VALUES ('demo','omitted');
            CREATE TABLE databases(name TEXT, password TEXT);
            INSERT INTO databases VALUES ('demo_db','omitted');""")
            self.assertEqual(panel_info(db.serialize()), (['demo'],['demo_db']))
            db.executescript('DROP TABLE users; CREATE VIEW users AS SELECT password AS username FROM databases')
            self.assertEqual(panel_info(db.serialize()), ([],['demo_db']))
        finally:
            db.close()

    def test_mapper_link_text(self):
        class Fake:
            def link_target(self,path):
                return '/dev/dm-1' if path in ('/dev/disk/by-uuid/sample','/dev/mapper/vg--a-site--lv') else ''
        self.assertEqual(device_aliases(Fake(),'sample',[('vg-a','site-lv')])[0],'site-lv')
        self.assertIsNone(device_aliases(Fake(),'other',[('vg-a','site-lv')]))
