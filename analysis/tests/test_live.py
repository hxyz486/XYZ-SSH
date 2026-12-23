"""Run: python -m unittest discover -s tests -p test_live.py

No database, SSH daemon or listener is used. Drivers are isolated behind
in-memory DB-API fixtures. An EOF test also exercises both real drivers.
"""
from contextlib import ExitStack
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "work" / "deps")]
from live import LiveDB, LiveError, _ChannelSocket


class Channel:
    def __init__(self):
        self.opens = []
        self.closes = 0
        self.timeout = None

    def settimeout(self, value):
        self.timeout = value

    def makefile(self, mode, /):
        self.opens.append(mode)
        # An EOF-only stream: a real driver cannot complete a handshake.
        class Empty(io.BytesIO):
            def write(self, data):
                return len(data)
        return Empty()

    def close(self):
        self.closes += 1


class SSH:
    def __init__(self):
        self.channels = []
        self.authenticated = True

    def get_transport(self):
        return self

    def is_active(self):
        return True

    def is_authenticated(self):
        return self.authenticated

    def open_channel(self, kind, target, source, timeout):
        channel = Channel()
        self.channels.append((kind, target, source, timeout, channel))
        return channel


class Cursor:
    def __init__(self, db):
        self.db = db
        self.rows = []

    def execute(self, sql, args=()):
        db = self.db
        db.calls.append((sql, args))
        if sql in ("START TRANSACTION READ ONLY", "BEGIN READ ONLY"):
            assert not db.in_tx
            db.in_tx = True
            return
        assert db.in_tx and sql.startswith("SELECT") and ";" not in sql
        if "information_schema.COLUMNS" in sql or "pg_catalog.pg_class" in sql:
            self.rows = [r for r in db.meta if not args or r[:2] == args]
            return
        if db.fail:
            raise OSError("do not disclose private error details")
        assert sql.endswith("LIMIT 51 OFFSET %s")
        offset, = args
        if "orders" in sql:
            self.rows = db.data[offset:offset+51]
        else:
            self.rows = db.account_rows


    def fetchmany(self, n):
        return self.rows[:n]

    def close(self):
        self.db.cursors_closed += 1


class FakeDB:
    def __init__(self, engine):
        schema = "warehouse" if engine == "mysql" else "public"
        self.meta = [
            (schema, "orders", "id", "int", 1),
            (schema, "orders", "qty", "int4", 0),
            (schema, "orders", "status", "varchar", 0),
            (schema, "orders", "created_at", "timestamp", 0),
            (schema, "orders", "password", "varchar", 0),
            (schema, "orders", "account_id", "int4", 0),
            (schema, "orders", "private_key", "text", 0),
            (schema, "orders", "access_token", "varchar", 0),
            (schema, "orders", "order_no", "varchar", 0),
            (schema, "orders", "amount", "decimal", 0),
            (schema, "orders", "title", "text", 0),
            (schema, "orders", "bytes", "blob", 0),
            (schema, "orders", "qty;bad", "int", 0),
            (schema, "contacts", "id", "int", 1),
            (schema, "sessions", "created_at", "timestamp", 0),
            (schema, "sessions", "payload", "text", 0),
            (schema, "accounts", "id", "int", 1),
            (schema, "accounts", "username", "varchar", 0),
            (schema, "accounts", "real_name", "varchar", 0),
            (schema, "accounts", "phone", "varchar", 0),
            (schema, "accounts", "ip", "inet", 0),
            (schema, "accounts", "email", "varchar", 0),
            (schema, "accounts", "address", "text", 0),
            (schema, "accounts", "备注 文本", "text", 0),
            (schema, "accounts", "password_hash", "text", 0),
            (schema, "accounts", "api_key", "varchar", 0),
            (schema, "accounts", "session_token", "varchar", 0),
            (schema, "user", "nickname", "varchar", 0),
            (schema, "admin", "username", "varchar", 0),
            (schema, "customer", "email", "varchar", 0),
            (schema, "bad'query", "qty", "int", 0),
            (schema, "memo", "content", "text", 0),
            ("another" if engine == "mysql" else "pg_catalog", "objects", "id", "int", 1),
        ]
        self.data = [(str(i), "57", "待分拣", "2026-02-03 01:02:03", "123", "PO-90001-AA",
                      "570.30", "业务备注") for i in range(62)]
        self.data[1] = ("1", "1", "已出库", None, "123", "PO-002-AA", "34.20", "文" * 1025)
        self.account_rows = [("7", "operator", "林测试", "202-555-0134", "192.0.2.15",
                              "example@example.invalid", "示例市测试路 8 号", "待复核"),
                             ("8", "reader", "何样本", "202-555-0149", "192.0.2.16",
                              "other@example.invalid", "示例路 32 号", "password=DO_NOT_DISPLAY_THIS")]
        self.calls = []
        self.password = b"unused-fixture"
        self.auth = object()
        self.in_tx = self.fail = False
        self.closes = self.cursors_closed = self.rollbacks = 0

    def connect(self, sock):
        self.sock = sock
        sock.makefile("rb")

    def cursor(self):
        return Cursor(self)

    def rollback(self):
        self.rollbacks += 1
        self.in_tx = False

    def close(self):
        self.closes += 1


def options(engine):
    return dict(engine=engine, database="warehouse", user="viewer", password="示例，不保存",
                port=3306 if engine == "mysql" else 5432)


class LiveTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.socket = self.stack.enter_context(patch("socket.create_connection", side_effect=AssertionError))
        self.local = self.stack.enter_context(patch("socket.socket.bind", side_effect=AssertionError))
        self.db = LiveDB()
        self.addCleanup(self.db.close)
        self.ssh = SSH()

    def tearDown(self):
        self.socket.assert_not_called()
        self.local.assert_not_called()

    def connect(self, engine):
        conn = FakeDB(engine)

        def pg(**kwargs):
            conn.sock = kwargs["sock"]
            conn.sock.makefile(mode="rwb")
            return conn

        if engine == "mysql":
            api = patch("pymysql.connect", return_value=conn)
        else:
            api = patch("pg8000.dbapi.connect", side_effect=pg)
        request = options(engine)
        request["host"] = "ignored"
        with api as driver:
            result = self.db.connect(self.ssh, request)
            driver.assert_called_once()
            kwargs = driver.call_args.kwargs
            self.assertEqual(kwargs["host"], "127.0.0.1")
            self.assertEqual(kwargs["database"], request["database"])
            self.assertEqual(kwargs["user"], request["user"])
            if engine == "mysql":
                self.assertTrue(kwargs["defer_connect"])
                self.assertFalse(kwargs["local_infile"])
                self.assertTrue(kwargs["ssl_disabled"])
                self.assertEqual(kwargs["password"], request["password"].encode("utf8"))
            else:
                self.assertFalse(kwargs["ssl_context"])
                self.assertIn("statement_timeout", kwargs["startup_params"]["options"])
                self.assertTrue(conn.autocommit)
        kind, target, source, timeout, channel = self.ssh.channels[-1]
        self.assertEqual((kind, target, source), ("direct-tcpip", ("127.0.0.1", request["port"]),
                                                 ("127.0.0.1", 0)))
        self.assertIs(conn.sock.channel, channel)
        self.assertGreater(timeout, 0)
        self.assertEqual(channel.opens, ["rb" if engine == "mysql" else "rwb"])
        self.assertFalse(conn.password)
        self.assertIsNone(conn.auth)
        return conn, result

    def test_mysql_and_postgres(self):
        for engine in ("mysql", "postgres"):
            with self.subTest(engine=engine):
                conn, result = self.connect(engine)
                self.assertEqual(len(result["tables"]), 8)
                self.assertIsNone(result["tables"][0]["rows"])
                self.assertEqual(result["tables"][0]["hiddenCols"], ["password", "private_key", "access_token"])
                self.assertEqual(result["tables"][0]["unavailableCols"], ["bytes"])
                result["tables"][0]["cols"][0] = "bad"
                first, last = self.db.page(0, 0), self.db.page(0, 1)
                self.assertEqual(len(first["preview"]), 50)
                self.assertTrue(first["more"])
                self.assertEqual(first["preview"][1]["status"], "已出库")
                self.assertEqual(first["preview"][0]["account_id"], "123")
                self.assertEqual(first["preview"][0]["order_no"], "PO-90001-AA")
                self.assertEqual(first["preview"][0]["amount"], "570.30")
                self.assertEqual(first["preview"][1]["title"],"文"*1025)
                self.assertIsNone(first["preview"][1]["created_at"])
                self.assertEqual(len(last["preview"]), 12)
                self.assertFalse(last["more"])
                self.assertEqual(last["preview"][0]["id"], "50")
                self.assertFalse(self.db.page(2, 0)["preview"])
                self.assertEqual(conn.rollbacks, 3)
                self.assertEqual(conn.cursors_closed, 3)
                self.assertFalse(conn.in_tx)
                sql, args = conn.calls[-1]
                self.assertEqual(args, (50,))
                self.assertIn("ORDER BY", sql)
                self.assertIn("LEFT(CAST", sql)
                self.assertIn("READ ONLY", conn.calls[0][0])
                self.assertIn("BASE TABLE" if engine == "mysql" else "c.relkind = 'r'", conn.calls[1][0])
                if engine == "postgres":
                    self.assertIn('FROM ONLY "public"."orders"', sql)
                self.assertIn(",16385)", sql)
                for blocked in ("password", "private_key", "access_token", "bad", "bytes"):
                    self.assertNotIn(blocked, json.dumps([first, last, sql]))
                self.db.close()
                self.db.close()
                self.assertEqual(conn.closes, 1)
                self.assertEqual(self.ssh.channels[-1][-1].closes, 1)
                with self.assertRaises(LiveError):
                    self.db.page(0, 0)

    def test_account_and_contact_fields(self):
        for engine in ("mysql", "postgres"):
            with self.subTest(engine=engine):
                conn, result = self.connect(engine)
                names = [t["name"].split(".")[-1] for t in result["tables"]]
                self.assertEqual(set(names), {"orders", "contacts", "sessions", "accounts",
                                              "user", "admin", "customer", "memo"})
                index = names.index("accounts")
                sensitive = ["password_hash", "api_key", "session_token"]
                self.assertEqual(result["tables"][index]["hiddenCols"], sensitive)
                body = self.db.page(index, 0)
                self.assertEqual(body["cols"], ["id", "username", "real_name", "phone", "ip",
                                               "email", "address", "备注 文本"])
                self.assertTrue(tuple(body["preview"][0].values()) == conn.account_rows[0])
                self.assertFalse("DO_NOT_DISPLAY_THIS" in json.dumps(body))
                sql = conn.calls[-1][0]
                for key in sensitive:
                    self.assertNotIn(key, sql)
                    self.assertNotIn(key, body["cols"])
                sent = len(conn.calls)
                self.assertEqual(self.db.page(names.index("sessions"), 0)["cols"], [])
                self.assertEqual(len(conn.calls), sent)
                self.db.close()

    def test_invalid_logins_do_not_open_channels(self):
        for key, invalid in (("port", True), ("port", 0), ("port", 65536), ("port", "22/80"),
                             ("engine", "other"), ("user", ""), ("user", "\x00"),
                             ("password", None), ("password", "a\x00b"), ("database", ""),
                             ("database", "mysql"), ("database", "bad;query")):
            with self.subTest(key=key, invalid=invalid), self.assertRaises(LiveError):
                self.db.connect(self.ssh, {**options("mysql"), key: invalid})
        self.ssh.authenticated = False
        with self.assertRaises(LiveError):
            self.db.connect(self.ssh, options("mysql"))
        self.assertEqual(self.ssh.channels, [])

    def test_large_table_page_bounds(self):
        for engine in ("mysql", "postgres"):
            with self.subTest(engine=engine):
                conn, catalog = self.connect(engine)
                self.assertEqual(catalog["pageSize"], 50)
                self.assertGreater(catalog["maxPages"], 50_000)
                sample = conn.data[0]

                class Rows:
                    def __getitem__(self, span):
                        return [(str(i + 1), *sample[1:]) for i in range(span.start, span.stop)]

                conn.data = Rows()
                data = self.db.page(0, 23_000)
                self.assertEqual(conn.calls[-1][1], (1_150_000,))
                self.assertEqual(data["preview"][0]["id"], "1150001")
                self.assertEqual(data["maxPages"], catalog["maxPages"])
                self.assertEqual(data["pageSize"], 50)
                self.assertTrue(data["more"])
                self.assertFalse(data["limitReached"])
                last = self.db.page(0, 49_999)
                self.assertEqual(conn.calls[-1][1], (2_499_950,))
                self.assertEqual(last["preview"][-1]["id"], "2500000")
                self.assertTrue(last["more"])
                self.assertFalse(last["limitReached"])
                self.assertEqual(self.db.page(0, 50_000)["preview"][0]["id"], "2500001")
                with self.assertRaises(LiveError):
                    self.db.page(0, catalog["maxPages"])
                self.assertEqual(conn.rollbacks, 4)
                self.db.close()

    def test_invalid_page_never_sent(self):
        conn, _ = self.connect("mysql")
        before = list(conn.calls)
        for index, page in ((0, -1), (0, 2**53), (0, "5"), (False, 0), (-1, 0), (0, True),
                            (8, 0), ("orders", 0), (0, 1.2)):
            with self.assertRaises(LiveError):
                self.db.page(index, page)
        self.assertEqual(before, conn.calls)

    def test_changed_schema_and_query_failure(self):
        conn, _ = self.connect("postgres")
        conn.meta.pop(1)
        with self.assertRaisesRegex(LiveError, "结构"):
            self.db.page(0, 0)
        self.assertFalse(any(" LIMIT 51 OFFSET" in sql for sql, _ in conn.calls))
        self.assertEqual(conn.rollbacks, 2)
        self.assertEqual(conn.closes, 1)
        conn, _ = self.connect("mysql")
        conn.fail = True
        with self.assertRaises(LiveError) as error:
            self.db.page(0, 0)
        self.assertNotIn("disclose", str(error.exception))
        self.assertEqual(conn.rollbacks, 2)
        self.assertEqual(conn.closes, 1)
        self.assertEqual(self.ssh.channels[-1][-1].closes, 1)

    def test_actual_drivers_on_closed_stream_have_no_network_fallback(self):
        for engine in ("mysql", "postgres"):
            with self.subTest(engine=engine), self.assertRaises(LiveError) as error:
                self.db.connect(self.ssh, options(engine))
            self.assertNotIn("示例", str(error.exception))
            self.assertEqual(self.ssh.channels[-1][-1].opens, ["rb" if engine == "mysql" else "rwb"])
            self.assertEqual(self.ssh.channels[-1][-1].closes, 1)
        self.assertEqual(len(self.ssh.channels), 2)

    def test_input_budget_and_value_rules(self):
        sock = _ChannelSocket(Channel())
        sock.makefile(mode="rwb")
        with self.assertRaises(OSError):
            with sock.bounded(3, 100):
                sock.read(101)
        self.assertTrue(sock.closed)


if __name__ == "__main__":
    unittest.main()
