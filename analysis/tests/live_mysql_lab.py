"""Windows loopback test for bridge.py or a freshly packaged XYZ-Core.exe.

python tests/live_mysql_lab.py [--core PATH] [--mysql-bin PATH] [--large]

Needs the installed Windows MySQL 8.4 tools and psutil. Creates an empty
temporary instance and restricts the SSH fixture to that instance. No existing
databases, service controls, client option files or SSH profiles are used.
"""
import argparse
from contextlib import contextmanager, suppress
import json
import os
from pathlib import Path
import queue
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

import paramiko
import psutil
import test_transport

ROOT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"


def _check(condition, message):
    if not condition:
        raise RuntimeError(message)


@contextmanager
def mysql_fixture(home, bin_dir, large=False):
    """Initialize only a fresh datadir, and verify its listening process."""
    daemon, admin = bin_dir / "mysqld.exe", bin_dir / "mysqladmin.exe"
    _check(daemon.is_file() and admin.is_file(), "Missing MySQL 8.4 tools")
    data, bootstrap = home / "data", home / "setup.sql"
    _check(not data.exists() and not bootstrap.exists(), "Fresh directory required")
    quiet = dict(cwd=home, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                 stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    options = [str(daemon), "--no-defaults", "--basedir=" + bin_dir.parent.as_posix(),
               "--datadir=" + data.as_posix(), "--tmpdir=" + home.as_posix(), "--console"]
    subprocess.run(options + ["--initialize"], timeout=90, check=True, **quiet)
    with socket.socket(socket.AF_INET) as probe:
        probe.bind((HOST, 0))
        target = probe.getsockname()
    reader, stop = secrets.token_urlsafe(25), secrets.token_urlsafe(25)
    rows = ",".join(f"({i},{i+20},'completed','2026-12-01 10:30:00')" for i in range(1, 63))
    statements = [
        "SET NAMES utf8mb4",
        "CREATE DATABASE warehouse CHARACTER SET utf8mb4",
        "CREATE TABLE warehouse.orders (id INT UNSIGNED PRIMARY KEY, qty INT NOT NULL, "
        "status VARCHAR(30), created_at DATETIME, password VARCHAR(50), account_id INT, "
        "access_token VARCHAR(90), extra_qty INT AS (qty + 1)) ENGINE=InnoDB",
        "INSERT INTO warehouse.orders(id,qty,status,created_at) VALUES " + rows,
        "CREATE TABLE warehouse.accounts (id INT PRIMARY KEY, username VARCHAR(30), "
        "real_name VARCHAR(60), phone VARCHAR(30), email VARCHAR(100), ip VARCHAR(60), "
        "address VARCHAR(200), remark TEXT, order_no VARCHAR(40), amount DECIMAL(10,2), "
        "password_hash VARCHAR(80), api_key VARCHAR(80), private_key TEXT, session_token TEXT, "
        "payload BLOB, description TEXT) ENGINE=InnoDB",
        "INSERT INTO warehouse.accounts VALUES (1,'fixture_reader','林测试','202-555-0134',"
        "'example@example.invalid','192.0.2.15','示例市测试路 8 号','待复核','AZ-9-001','57.20',"
        "'NEVER_RETURN_MARKER','NEVER_RETURN_MARKER','NEVER_RETURN_MARKER','NEVER_RETURN_MARKER',"
        "'NEVER_RETURN_MARKER',REPEAT('文',1100))",
        "INSERT INTO warehouse.accounts (id, remark) VALUES (2,'password=NEVER_RETURN_MARKER')",
        "CREATE TABLE warehouse.sessions (id INT PRIMARY KEY, status VARCHAR(80))",
        "INSERT INTO warehouse.sessions VALUES (1,'NEVER_RETURN_MARKER')",
        "CREATE VIEW warehouse.hidden_view AS SELECT id,qty FROM warehouse.orders",
        f"CREATE USER 'demo_read'@'127.0.0.1' IDENTIFIED BY '{reader}'",
        "GRANT SELECT ON warehouse.* TO 'demo_read'@'127.0.0.1'",
        f"CREATE USER 'demo_end'@'127.0.0.1' IDENTIFIED BY '{stop}'",
        "GRANT SHUTDOWN ON *.* TO 'demo_end'@'127.0.0.1'",
    ]
    if large:
        statements += [
            "CREATE TABLE warehouse.page_fixture (id INT PRIMARY KEY) ENGINE=InnoDB",
            "INSERT INTO warehouse.page_fixture WITH RECURSIVE numbers(n) AS "
            "(SELECT 0 UNION ALL SELECT n+1 FROM numbers WHERE n < 999) "
            "SELECT a.n + b.n*1000 + 1 FROM numbers a CROSS JOIN numbers b UNION ALL "
            "SELECT 1000001 + a.n + b.n*1000 FROM numbers a CROSS JOIN numbers b "
            "WHERE a.n + b.n*1000 <= 150000",
        ]
    bootstrap.write_text(";\n".join(statements) + ";\n", encoding="utf8")
    options += ["--bind-address=" + HOST, f"--port={target[1]}", "--mysqlx=OFF", "--skip-name-resolve",
                "--skip-log-bin", "--skip-performance-schema", "--secure-file-priv=NULL",
                "--init-file=" + bootstrap.as_posix(), "--innodb-buffer-pool-size=64M"]
    process = subprocess.Popen(options, **quiet)
    owner = psutil.Process(process.pid)
    workers = set()

    def owned_listeners():
        # On Windows the server may start an independent worker process.
        if process.poll() is None:
            for child in [owner] + owner.children():
                with suppress(psutil.NoSuchProcess):
                    if (Path(child.exe()) == daemon
                            and "--datadir=" + data.as_posix() in child.cmdline()):
                        workers.add(child)
        found = []
        for worker in workers:
            with suppress(psutil.NoSuchProcess):
                if worker.is_running():
                    found.extend((conn.laddr.ip, conn.laddr.port)
                                 for conn in worker.net_connections("tcp") if conn.status == "LISTEN")
        return found

    def verified():
        return owned_listeners() == [target]

    try:
        deadline = time.monotonic() + 35
        while not verified():
            _check(process.poll() is None and time.monotonic() < deadline,
                   "Temporary MySQL process did not start")
            time.sleep(.15)
        time.sleep(4 if large else .5)
        bootstrap.unlink()
        _check(verified(), "Isolated MySQL listener changed")
        yield target, reader, verified
    finally:
        if verified():
            # This one-time account can only stop the verified disposable server.
            with suppress(subprocess.SubprocessError):
                subprocess.run([str(admin), "--no-defaults", "--no-login-paths", "--protocol=TCP",
                                "--host=" + HOST, f"--port={target[1]}", "--user=demo_end",
                                "--ssl-mode=REQUIRED", "shutdown"],
                               env={**os.environ, "MYSQL_PWD": stop}, timeout=18, check=True, **quiet)
        with suppress(subprocess.TimeoutExpired):
            process.wait(timeout=6)
        for worker in workers:
            with suppress(psutil.NoSuchProcess):
                if (worker.is_running() and Path(worker.exe()) == daemon
                        and "--datadir=" + data.as_posix() in worker.cmdline()):
                    worker.terminate()
                    worker.wait(timeout=8)
        _check(process.poll() is not None and not owned_listeners(), "Temporary worker still running")


def _relay(src, dst):
    with suppress(EOFError, OSError):
        while chunk := src.recv(32768):
            dst.sendall(chunk)


@contextmanager
def ssh_fixture(home, target, verified):
    class OnlyFixture(test_transport.TestServer):
        def check_channel_direct_tcpip_request(self, chanid, origin, destination):
            if origin != (HOST, 0) or destination != target or not verified():
                return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

            def connect():
                transport = self.lab.clients[0]
                channel = transport.accept(8)
                while channel is not None and channel.get_id() != chanid:
                    channel = transport.accept(8)
                if channel is None or not verified():
                    return
                with suppress(EOFError, OSError), channel, socket.create_connection(target, 12) as own:
                    threading.Thread(target=_relay, args=(own, channel), daemon=True).start()
                    _relay(channel, own)

            threading.Thread(target=connect, daemon=True).start()
            return paramiko.OPEN_SUCCEEDED

    with patch.object(test_transport, "TestServer", OnlyFixture):
        lab = test_transport.Lab(home / "ssh")
        try:
            yield lab
        finally:
            lab.close()


@contextmanager
def connected_bridge(home, command, lab, reader):
    """Isolated, authenticated SSH session for both database engine tests."""
    proc = subprocess.Popen(command, cwd=home, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
                            env=dict(os.environ, LOCALAPPDATA=str(home), USERPROFILE=str(home),
                                     APPDATA=str(home), PYTHONDONTWRITEBYTECODE="1"))
    pending = queue.Queue()

    def listen():
        for line in proc.stdout:
            pending.put(json.loads(line))

    def send(op, **kwargs):
        proc.stdin.write((json.dumps(dict(op=op, id=1, **kwargs)) + "\n").encode("utf8"))
        proc.stdin.flush()

    def get(kind):
        end = time.monotonic() + 25
        while time.monotonic() < end:
            try:
                msg = pending.get(timeout=.5)
            except queue.Empty:
                _check(proc.poll() is None, "Bridge exited")
                continue
            _check(lab.password not in str(msg) and reader not in str(msg), "Private value in IPC response")
            _check("NEVER_RETURN_MARKER" not in str(msg), "Private fixture value in IPC response")
            if msg["type"] == "output":
                send("ack")
            if msg["type"] == kind:
                return msg
            if msg["type"] in ("dbError", "dbWorkError", "exit"):
                raise RuntimeError(msg.get("message", "Bridge error"))
        raise TimeoutError(kind)

    threading.Thread(target=listen, daemon=True).start()
    try:
        get("online")
        profile = dict(name="fixture", host=HOST, port=lab.port, user="fixture", key="", autoAnalyze=False)
        send("start", shell="ssh", profile=profile, password=lab.password, cols=90, rows=25)
        _check(get("trust")["fp"] == lab.key.fingerprint, "SSH fingerprint mismatch")
        send("trust", accept=True)
        get("ready")
        yield send, get
        send("dbClose")
        get("dbClosed")
        send("input", data="healthy")
        get("output")
        send("close")
        send("quit")
        _check(proc.wait(timeout=10) == 0, "Bridge shutdown failed")
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=10)


def table_jobs(home, send, get, cat, table, accounts, pattern, expected, empty):
    serial=10
    def action(name, **opts):
        nonlocal serial
        serial+=1
        send("dbWork", requestId=serial, live=True, connectionId=cat["connectionId"], action=name, **opts)
        response=get("dbWorkDone")
        _check(response["requestId"]==serial, "Wrong database task")
        return response["result"]
    send("dbWork",requestId=5,action="empty",live=True,connectionId="old")
    _check(get("dbWorkError")["requestId"]==5,"Stale database handle")
    _check(action("empty")["empty"]==empty,"Wrong empty tables")
    cards=action("cards",indices=[accounts])["cards"]
    _check(len(cards)==1 and cards[0]["rows"] and set(cards[0]["rows"][0])=={"name","role","state","admin"},
           "Incorrect account summary")
    result=action("search",index=table,query=pattern,regex=True)
    _check(result["count"]==expected and result["scanned"]==62,"Wrong stream search count")
    _check(result["hits"][-1]["position"]==62,"Missing last row")
    dest=home/"records.json"
    summary=action("export",index=table,localPath=str(dest))
    rows=json.loads(dest.read_text("utf-8"))
    _check(summary["count"]==len(rows)==62 and rows[-1]["id"]=="62","Incomplete JSON export")
    _check("NEVER_RETURN_MARKER" not in str(rows),"Protected values in output")
    if len(cat["tables"])<=3:
        result=action("search",index=table,query=pattern,regex=True,allTables=True)
        _check(result["count"]==expected,"Database search count")
    print("PASS live stream, empty detection, account cards, regex, export and session isolation")


def exercise(home, command, lab, target, reader, large=False):
    with connected_bridge(home, command, lab, reader) as (send, get):
        send("dbConnect", engine="mysql", database="warehouse", user="demo_read",
             password=reader, port=target[1])
        cat = get("dbCatalog")["database"]
        indexes = {t["name"]: i for i, t in enumerate(cat["tables"])}
        expected_tables = {"orders", "accounts", "sessions"}
        if large:
            expected_tables.add("page_fixture")
        _check(set(indexes) == expected_tables, "Unexpected catalog tables")
        _check(cat["pageSize"] == 50 and cat["maxPages"] > 50000, "Wrong catalog paging limits")
        table_jobs(home,send,get,cat,indexes["orders"],indexes["accounts"],"^completed$",62,[])
        accounts = cat["tables"][indexes["accounts"]]
        _check(accounts["hiddenCols"] == ["password_hash", "api_key", "private_key", "session_token"],
               "Credential projection check failed")
        _check(accounts["unavailableCols"] == ["payload"], "Binary projection check failed")
        send("dbPage", index=indexes["accounts"], page=0)
        body = get("dbRows")["data"]
        _check(len(body["preview"]) == 2, "Missing account rows")
        expected = dict(id="1", username="fixture_reader", real_name="林测试", phone="202-555-0134",
                        email="example@example.invalid", ip="192.0.2.15", address="示例市测试路 8 号",
                        remark="待复核", order_no="AZ-9-001", amount="57.20",
                        description="文" * 1100)
        _check(body["cols"] == list(expected), "Unexpected account columns")
        _check(body["preview"][0] == expected, "Business account fields differ")
        _check(body["preview"][1]["remark"] == "已遮蔽", "Authentication material in free text")
        send("dbPage", index=indexes["sessions"], page=0)
        body = get("dbRows")["data"]
        _check(not body["cols"] and not body["preview"], "Session table should be metadata only")
        for page, count in enumerate((50, 12)):
            send("dbPage", index=indexes["orders"], page=page)
            body = get("dbRows")["data"]
            _check(body["more"] == (page == 0) and len(body["preview"]) == count, "Wrong pagination")
            for i, row in enumerate(body["preview"], start=page * 50 + 1):
                _check(row == dict(id=str(i), qty=str(i + 20), status="completed",
                                   created_at="2026-12-01 10:30:00", account_id=None), "Unexpected business row")
        if large:
            for page, count in ((22999, 50), (23000, 1)):
                send("dbPage", index=indexes["page_fixture"], page=page)
                body = get("dbRows")["data"]
                _check(body["maxPages"] == cat["maxPages"] and not body["limitReached"], "Wrong large page limit")
                _check(len(body["preview"]) == count and body["more"] == (count == 50),
                       "Wrong pagination beyond one million rows")
                for offset, row in enumerate(body["preview"]):
                    _check(row["id"] == str(1 + page * 50 + offset), "Incorrect large offset")


def main():
    if os.name != "nt":
        raise RuntimeError("Windows MySQL test only")
    parser = argparse.ArgumentParser()
    parser.add_argument("--core", type=Path)
    parser.add_argument("--large", action="store_true", help="Test 1,150,001 synthetic rows")
    parser.add_argument("--mysql-bin", type=Path, default=
                        Path(os.environ["LOCALAPPDATA"]) / "Programs/MySQL/mysql-8.4.9-winx64/bin")
    opts = parser.parse_args()
    command = ([str(opts.core.resolve(strict=True))] if opts.core else
               [sys.executable, str(ROOT / "bridge.py")])
    with tempfile.TemporaryDirectory(prefix="hxy-live-") as temp:
        home = Path(temp).resolve()
        with mysql_fixture(home, opts.mysql_bin.resolve(), opts.large) as (target, reader, verified):
            with ssh_fixture(home, target, verified) as lab:
                exercise(home, command, lab, target, reader, opts.large)
    _check(not home.exists(), "Leftover temporary files")
    print("PASS authentic SSH host verification, MySQL 8.4, accounts and contacts, protected columns, 50 + 12 rows, "
          "SSH reuse and fixture cleanup")
    if opts.large:
        print("PASS synthetic MySQL table at offsets 1,149,950 and 1,150,000")


if __name__ == "__main__":
    main()

