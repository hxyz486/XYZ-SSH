"""Run PostgreSQL against an isolated Windows data directory and loopback SSH.

python analysis/tests/live_postgres_lab.py --pg-bin PATH [--core PATH]
Needs initdb, pg_ctl, postgres, psutil, Paramiko and the project's pg8000.
No running services, saved connections or evidence files are used.
"""
import argparse
from contextlib import closing, contextmanager
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile

import psutil
from live_mysql_lab import HOST, ROOT, _check, connected_bridge, ssh_fixture, table_jobs

sys.path.insert(0, str(ROOT / "work" / "deps"))
from pg8000 import dbapi


@contextmanager
def postgres_fixture(home, bin_dir):
    data, pwfile = home / "pgdata", home / "init.pw"
    ctl, init, exe = (bin_dir / (name + ".exe") for name in ("pg_ctl", "initdb", "postgres"))
    _check(all(f.is_file() for f in (ctl, init, exe)), "Missing PostgreSQL binaries")
    _check(not data.exists() and not pwfile.exists(), "Fresh directory required")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PG")}
    env.update(APPDATA=str(home), LOCALAPPDATA=str(home), USERPROFILE=str(home))
    quiet = dict(cwd=home, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                 env=env, creationflags=subprocess.CREATE_NO_WINDOW, check=True, timeout=60)
    owner, reader = secrets.token_urlsafe(28), secrets.token_urlsafe(28)
    pwfile.write_text(owner + "\n", encoding="ascii")
    subprocess.run([init, "-D", data, "-U", "hxy_owner", "--pwfile=" + str(pwfile),
                    "--encoding=UTF8", "--locale=C", "--auth=scram-sha-256", "--no-sync"], **quiet)
    pwfile.unlink()
    with socket.socket() as probe:
        probe.bind((HOST, 0))
        target = probe.getsockname()
    args = [ctl, "-D", data, "-w", "-t", "30"]
    try:
        subprocess.run(args + ["-l", home / "postgres.log", "-o",
                               f"-h {HOST} -p {target[1]} -c shared_buffers=16MB", "start"], **quiet)
        pid = int((data / "postmaster.pid").read_text(encoding="utf8").splitlines()[0])
        process = psutil.Process(pid)

        def verified():
            return (process.is_running() and Path(process.exe()) == exe and
                    [(c.laddr.ip, c.laddr.port) for c in process.net_connections("tcp")
                     if c.status == "LISTEN"] == [target])

        _check(verified(), "Unexpected PostgreSQL listener")
        with closing(dbapi.connect(host=HOST, port=target[1], user="hxy_owner", password=owner,
                                   database="postgres", ssl_context=False, timeout=8)) as conn:
            conn.autocommit = True
            cur = conn.cursor()
            cur.execute(f"CREATE ROLE demo_read LOGIN PASSWORD '{reader}'")
            cur.execute("CREATE TABLE public.users (id int PRIMARY KEY, username text, admin boolean, "
                        "password_hash text, email text, avatar bytea)")
            cur.execute("INSERT INTO public.users SELECT n, '测试' || n, n = 1, 'NEVER_RETURN_MARKER', "
                        "NULL, NULL FROM generate_series(62, 1, -1) n")
            cur.execute("CREATE TABLE public.empty (id int PRIMARY KEY)")
            cur.execute("CREATE VIEW public.user_view AS SELECT id FROM public.users")
            cur.execute("GRANT SELECT ON public.users, public.empty, public.user_view TO demo_read")
            cur.close()
        yield target, reader, verified
    finally:
        if (data / "postmaster.pid").is_file():
            subprocess.run(args + ["-m", "fast", "stop"], **quiet)


def exercise(home, command, lab, target, reader):
    with connected_bridge(home, command, lab, reader) as (send, get):
        send("dbConnect", engine="postgres", database="postgres", user="demo_read",
             password=reader, port=target[1])
        cat = get("dbCatalog")["database"]
        indexes = {t["name"]: i for i, t in enumerate(cat["tables"])}
        _check(set(indexes) == {"public.empty", "public.users"}, "Unexpected catalog")
        idx = indexes["public.users"]
        table_jobs(home,send,get,cat,idx,idx,"^测试6[012]$",3,[indexes["public.empty"]])
        table = cat["tables"][idx]
        _check(table["hiddenCols"] == ["password_hash"] and table["unavailableCols"] == ["avatar"],
               "Wrong column classification")
        for page, count in enumerate((50, 12)):
            send("dbPage", index=idx, page=page)
            body = get("dbRows")["data"]
            _check(body["index"] == idx and body["page"] == page and body["more"] == (page == 0),
                   "Wrong page metadata")
            _check(len(body["preview"]) == count, "Wrong page size")
            for n, row in enumerate(body["preview"], 50 * page + 1):
                _check(row == dict(id=str(n), username=f"测试{n}", admin=str(n == 1).lower(), email=None),
                       "Unexpected values or primary key order")
        send("dbPage", index=indexes["public.empty"], page=0)
        data = get("dbRows")["data"]
        _check(not data["preview"] and not data["more"] and data["cols"] == ["id"], "Wrong empty page")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--core", type=Path)
    parser.add_argument("--pg-bin", type=Path, required=True)
    opts = parser.parse_args()
    command = [str(opts.core.resolve(strict=True))] if opts.core else [sys.executable, str(ROOT / "bridge.py")]
    with tempfile.TemporaryDirectory(prefix="hxy-test-pg-") as temp:
        home = Path(temp).resolve()
        with postgres_fixture(home, opts.pg_bin.resolve(strict=True)) as (target, reader, verified):
            with ssh_fixture(home, target, verified) as lab:
                exercise(home, command, lab, target, reader)
    _check(not home.exists(), "Temporary data left over")
    print("PASS PostgreSQL over SSH, public.users, 50 + 12 rows, empty page, SSH reuse and cleanup")
