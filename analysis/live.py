"""Read-only business data via one explicit, authenticated SSH channel.

The GUI can select a table by its catalog index and request a page. No host,
SQL text, schema name or table name from a page request is sent to a server.
"""
from contextlib import contextmanager, suppress
from dataclasses import dataclass
import re
import threading

from visibility import MAX_CHARS, protected_column, protected_table, visible_value


class LiveError(Exception):
    """Only fixed local messages in this class should be displayed."""


_PAGE = 50
# Keep client row numbers exactly representable in WebView, including the last row.
_MAX_PAGES = ((1 << 53) - 1) // _PAGE
_MAX_RELATIONS = 1500
_MAX_FIELDS = 20000
_CELL_PREFIX = MAX_CHARS + 1
_IO_TIMEOUT = 8
_LOCAL = "127.0.0.1"
_RESERVED = {"mysql", "information_schema", "sys", "performance_schema", "pg_catalog",
             "template0", "template1", "pg_toast"}
_NAME = re.compile(r"[\w$ -]{1,64}")

# Only built-in SQL scalar types with a predictable text representation. Blob,
# binary, extension and executable types remain visible as metadata only.
_SCALARS = frozenset("""
    tinyint smallint mediumint int integer bigint decimal numeric float double real
    int2 int4 int8 float4 float8 bool boolean bit varbit money oid
    char bpchar varchar tinytext text mediumtext longtext enum set name
    date year time timetz timestamp datetime timestamptz interval
    inet inet4 inet6 cidr macaddr macaddr8 uuid json jsonb xml
    point line lseg box path polygon circle
""".split())


def _identifier(value):
    return (isinstance(value, str) and _NAME.fullmatch(value) and value == value.strip()
            and value.casefold() not in {"__proto__", "constructor", "prototype"})


def _options(message):
    if not isinstance(message, dict):
        raise LiveError("请填写数据库连接信息。")
    engine, port, db, user, password = (
        message.get(k) for k in ("engine", "port", "database", "user", "password")
    )
    if engine not in ("mysql", "postgres"):
        raise LiveError("请选择 MySQL 或 PostgreSQL。")
    if isinstance(port, str) and re.fullmatch(r"[0-9]{1,5}", port):
        port = int(port)
    if type(port) is not int or not 1 <= port <= 65535:
        raise LiveError("数据库端口应为 1 至 65535 的整数。")
    if (not _identifier(db) or db.casefold() in _RESERVED
            or (engine == "postgres" and len(db.encode("utf8")) > 63)):
        raise LiveError("请指定一个有效的业务数据库名。")
    if (not isinstance(user, str) or not user.strip() or len(user) > 128
            or re.search(r"[\x00-\x1f\x7f\ud800-\udfff]", user)
            or (engine == "postgres" and len(user.encode("utf8")) > 63)):
        raise LiveError("请输入有效的数据库用户名。")
    if (not isinstance(password, str) or len(password) > 4096
            or re.search(r"[\x00\ud800-\udfff]", password)):
        raise LiveError("请检查数据库密码输入。")
    return engine, port, db, user, password


class _ChannelSocket:
    """The drivers only see the SSH channel. Bound each operation's input."""
    def __init__(self, channel):
        self.channel = channel
        self.stream = None
        self.remaining = 0
        self.closed = False
        try:
            channel.settimeout(_IO_TIMEOUT)
        except Exception:
            self.close()
            raise

    def makefile(self, mode="rb"):
        # Paramiko takes positional mode only, pg8000 uses the mode keyword.
        if self.stream is None:
            self.stream = self.channel.makefile(mode)
        return self

    def settimeout(self, seconds):
        self.channel.settimeout(seconds)

    def read(self, size):
        if not 0 <= size <= self.remaining:
            self.close()
            raise OSError("读取量超限")
        data = self.stream.read(size)
        self.remaining -= len(data)
        return data

    def sendall(self, data):
        self.channel.sendall(data)

    def write(self, data):
        return self.stream.write(data)

    def flush(self):
        self.stream.flush()

    def close(self):
        if not self.closed:
            self.closed = True
            with suppress(Exception):
                self.channel.close()
            if self.stream is not None:
                with suppress(Exception):
                    self.stream.close()

    @contextmanager
    def bounded(self, seconds, limit):
        self.remaining = limit
        timer = threading.Timer(seconds, self.close)
        timer.daemon = True
        timer.start()
        try:
            yield
            if self.closed:
                raise TimeoutError()
        finally:
            timer.cancel()


def _login(sock, engine, port, db, user, password):
    conn = None
    try:
        if engine == "mysql":
            import pymysql
            conn = pymysql.connect(
                host=_LOCAL, port=port, database=db, user=user, password=password.encode("utf8"),
                charset="utf8mb4", defer_connect=True, ssl_disabled=True, local_infile=False,
                connect_timeout=_IO_TIMEOUT, read_timeout=_IO_TIMEOUT, write_timeout=_IO_TIMEOUT,
                autocommit=True,
            )
            conn.connect(sock=sock)
        else:
            from pg8000 import dbapi
            conn = dbapi.connect(
                host=_LOCAL, port=port, database=db, user=user, password=password,
                sock=sock, ssl_context=False, tcp_keepalive=False, timeout=_IO_TIMEOUT,
                startup_params={"options": "-c search_path=pg_catalog -c statement_timeout=6000 "
                                "-c lock_timeout=2500 -c default_transaction_read_only=on"},
            )
            # Use explicit short read-only transactions for both drivers.
            conn.autocommit = True
        return conn
    finally:
        if conn is not None:
            # Both libraries retain login inputs for potential reconnects.
            # This viewer never reconnects without a new explicit user action.
            conn.password = b""
            if hasattr(conn, "auth"):
                conn.auth = None



# Exclude views, generated fields, foreign tables, PostgreSQL system schemas,
# row-security policies, non-built-in types and proxy storage engines. Keep the
# query scoped to the connected database even for privileged database users.
_MYSQL = """SELECT /*+ MAX_EXECUTION_TIME(6000) */
       c.TABLE_SCHEMA, c.TABLE_NAME, c.COLUMN_NAME, c.DATA_TYPE,
       CASE WHEN c.COLUMN_KEY = 'PRI' THEN 1 ELSE 0 END
FROM information_schema.COLUMNS AS c
JOIN information_schema.TABLES AS t
  ON c.TABLE_SCHEMA = t.TABLE_SCHEMA AND c.TABLE_NAME = t.TABLE_NAME
WHERE c.TABLE_SCHEMA = DATABASE() AND t.TABLE_TYPE = 'BASE TABLE'
  AND t.ENGINE IN ('InnoDB','MyISAM','Aria','MEMORY')
  AND LOCATE('VIRTUAL GENERATED',c.EXTRA) = 0
  AND LOCATE('STORED GENERATED',c.EXTRA) = 0
  AND LOCATE('select',c.PRIVILEGES) > 0"""
_POSTGRES = """SELECT n.nspname, c.relname, a.attname, t.typname,
       CASE WHEN a.attnum = ANY(i.indkey) THEN 1 ELSE 0 END
FROM pg_catalog.pg_class AS c
JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
JOIN pg_catalog.pg_attribute AS a ON a.attrelid = c.oid
JOIN pg_catalog.pg_type AS t ON t.oid = a.atttypid
LEFT JOIN pg_catalog.pg_index AS i ON i.indrelid = c.oid AND i.indisprimary
WHERE c.relkind = 'r' AND c.relpersistence <> 't' AND NOT c.relrowsecurity
  AND n.nspname <> 'information_schema' AND LEFT(n.nspname,3) <> 'pg_'
  AND a.attnum > 0 AND NOT a.attisdropped AND a.attgenerated = ''
  AND t.typnamespace = 'pg_catalog'::regnamespace
  AND pg_catalog.has_schema_privilege(n.oid,'USAGE')
  AND pg_catalog.has_column_privilege(c.oid,a.attnum,'SELECT')"""


@dataclass(frozen=True)
class _Table:
    schema: str
    name: str
    columns: tuple
    fields: tuple
    keys: tuple
    hidden: tuple
    unavailable: tuple
    protected: bool

    @property
    def cols(self):
        return [name for name, _ in self.fields]


def _catalog(cursor, engine, database, specific=None):
    mysql = engine == "mysql"
    sql = _MYSQL if mysql else _POSTGRES
    args = ()
    if specific:
        sql += ("\n AND c.TABLE_SCHEMA = %s AND c.TABLE_NAME = %s" if mysql else
                "\n AND n.nspname = %s AND c.relname = %s")
        args = specific.schema, specific.name
    sql += ("\nORDER BY c.TABLE_NAME, c.ORDINAL_POSITION" if mysql else
            "\nORDER BY n.nspname, c.relname, a.attnum")
    limit = 4096 if specific else _MAX_FIELDS
    cursor.execute(sql + f" LIMIT {limit + 1}", args)
    rows = cursor.fetchmany(limit + 1)
    clipped = len(rows) > limit
    tail = tuple(rows[-1][:2]) if clipped else None
    entries = {}
    for schema, name, column, datatype, primary in rows[:limit]:
        if not (_identifier(schema) and _identifier(name)) or (schema, name) == tail:
            continue
        if mysql:
            if schema != database:
                continue
        elif schema.casefold() in _RESERVED or schema.casefold().startswith("pg_"):
            continue
        key = schema, name
        if key not in entries and len(entries) >= _MAX_RELATIONS:
            clipped = True
            break
        if _identifier(column):
            entries.setdefault(key, []).append((column, datatype.casefold(), primary))
        else:
            clipped = True
    result = []
    for (schema, name), definition in entries.items():
        protected = protected_table(name) or protected_table(schema) or protected_table(database)
        cols, fields, keys, hidden, unavailable = [], [], [], [], []
        for column, datatype, primary in definition:
            cols.append(column)
            if protected or protected_column(column):
                hidden.append(column)
            elif datatype not in _SCALARS:
                unavailable.append(column)
            else:
                fields.append((column, datatype))
                if primary in (1, "1"):
                    keys.append(column)
        result.append(_Table(schema, name, tuple(cols), tuple(fields), tuple(keys),
                             tuple(hidden), tuple(unavailable), protected))
    return result, clipped


def _select_sql(engine, table, *, streaming=False):
    mysql = engine == "mysql"
    quote = "\x60" if mysql else '"'

    def ident(name):
        # Identifiers came from this connection's catalog, never the UI.
        if not _identifier(name):
            raise ValueError()
        return quote + name + quote

    target = ident(table.schema) + "." + ident(table.name)
    # Do not project protected columns. Returning one extra character lets
    # visible_value explicitly mark truncation instead of silently shortening.
    expressions = []
    for name, datatype in table.fields:
        expr = ident(name)
        if mysql and datatype == "bit":
            expr = f"CAST({expr} AS UNSIGNED)"
        text_type = "CHAR CHARACTER SET utf8mb4" if mysql else "pg_catalog.text"
        expressions.append(f"LEFT(CAST({expr} AS {text_type}),{_CELL_PREFIX})")
    projection = ", ".join(expressions)
    prefix = "SELECT /*+ MAX_EXECUTION_TIME(6000) */ " if mysql and not streaming else "SELECT "
    sql = prefix + projection + (" FROM " if mysql else " FROM ONLY ") + target
    if table.keys:
        sql += " ORDER BY " + ", ".join(ident(key) for key in table.keys)
    return sql


def _query(cursor, engine, table, page):
    sql = _select_sql(engine, table) + f" LIMIT {_PAGE + 1} OFFSET %s"
    cursor.execute(sql, (page * _PAGE,))
    return cursor.fetchmany(_PAGE + 1)


@contextmanager
def _readonly(conn, engine):
    cursor = conn.cursor()
    try:
        cursor.execute("START TRANSACTION READ ONLY" if engine == "mysql" else "BEGIN READ ONLY")
        yield cursor
    finally:
        try:
            conn.rollback()
        finally:
            cursor.close()


class LiveDB:
    """One explicitly selected database. Does not own the SSH client."""
    def __init__(self):
        self._lock = threading.RLock()
        self._sock = self._conn = None
        self._tables = ()
        self._engine = self._database = ""

    def connect(self, client, m):
        with self._lock:
            self.close()
            engine, port, db, user, password = _options(m)
            try:
                transport = client.get_transport()
                if transport is None or not transport.is_active() or not transport.is_authenticated():
                    raise LiveError("请先完成 SSH 登录。")
                channel = transport.open_channel(
                    "direct-tcpip", (_LOCAL, port), (_LOCAL, 0), timeout=_IO_TIMEOUT
                )
                if channel is None:
                    raise LiveError("SSH 服务器未能打开数据库通道。")
                self._sock = _ChannelSocket(channel)
                with self._sock.bounded(16, 12 * 1024**2):
                    self._conn = _login(self._sock, engine, port, db, user, password)
                    password = None
                    self._database, self._engine = db, engine
                    with _readonly(self._conn, engine) as cursor:
                        self._tables, clipped = _catalog(cursor, engine, db)
                note = (f"只读连接，每页 {_PAGE} 行。业务字段最多显示 {MAX_CHARS:,} 个字符。"
                        "认证字段、会话内容和二进制数据仅列出结构。")
                if clipped:
                    note += "表或字段数量较多，当前仅列出部分结果。"
                tables = []
                for t in self._tables:
                    label = t.name if engine == "mysql" else t.schema + "." + t.name
                    if t.protected:
                        basis = "认证或会话存储，仅显示表结构。"
                    elif not t.fields:
                        basis = "没有可预览的业务列。"
                    else:
                        basis = "按可见主键排序。" if t.keys else "没有可见主键，分页顺序可能变化。"
                        if t.hidden:
                            basis += f" {len(t.hidden)} 个认证相关字段不读取。"
                        if t.unavailable:
                            basis += f" {len(t.unavailable)} 个二进制或特殊类型字段仅显示列名。"
                    tables.append(dict(name=label, cols=list(t.columns), hiddenCols=list(t.hidden),
                                       unavailableCols=list(t.unavailable), rows=None, path="",
                                       note=basis, preview=[]))
                return dict(engine="MySQL" if engine == "mysql" else "PostgreSQL",
                            name=db, tables=tables, path="", note=note,
                            maxPages=_MAX_PAGES, pageSize=_PAGE)
            except LiveError:
                self.close()
                raise
            except Exception:
                self.close()
                raise LiveError("无法只读连接数据库。请核对端口、数据库名、登录信息和 SSH 转发权限。") from None

    def usable(self):
        with self._lock:
            return bool(self._conn is not None and self._sock is not None and not self._sock.closed
                        and not getattr(self._sock.channel, "closed", False)
                        and getattr(self._conn, "open", True))

    def stream(self, index, check):
        """One read-only statement. Do not refetch large OFFSET pages or hold a whole result."""
        with self._lock:
            if self._conn is None or type(index) is not int or not 0 <= index < len(self._tables):
                raise LiveError("数据库已断开或表目录已改变。")
            table = self._tables[index]
            if not table.fields:
                raise LiveError("此表仅列结构。")
            engine = self._engine
            check()
            with self._sock.bounded(900, 16 * 1024**2):
                with _readonly(self._conn, engine) as cursor:
                    current, _ = _catalog(cursor,engine,self._database,table)
                    if current != [table]:
                        raise LiveError("表结构或权限已变化，请重新连接数据库。")
                    sql = _select_sql(engine,table,streaming=True)
                    mysql = engine == "mysql"
                    if mysql:
                        from pymysql.cursors import SSCursor
                        rows = self._conn.cursor(SSCursor)
                    else:
                        cursor.execute("DECLARE hxy_rows NO SCROLL CURSOR FOR " + sql)
                        rows = cursor
                    finished = False
                    try:
                        if mysql:
                            rows.execute(sql)
                        yield table.cols
                        while True:
                            check()
                            self._sock.remaining = 32 * 1024**2
                            if not mysql:
                                cursor.execute("FETCH FORWARD 50 FROM hxy_rows")
                            batch = rows.fetchmany(_PAGE)
                            if not batch:
                                finished = True
                                break
                            for row in batch:
                                yield {name:visible_value(name,value)
                                       for (name,_),value in zip(table.fields,row,strict=True)}
                    finally:
                        if mysql:
                            # Avoid draining an unbounded result if a user cancels.
                            if not finished:
                                self._sock.close()
                            with suppress(Exception):
                                rows.close()

    def empty_tables(self, check):
        """Check existence in batches. Unknown counts remain visible."""
        with self._lock:
            if self._conn is None:
                raise LiveError("数据库已断开。")
            mysql = self._engine == "mysql"
            q = chr(96) if mysql else '"'
            with self._sock.bounded(120, 16 * 1024**2):
                with _readonly(self._conn,self._engine) as cursor:
                    current,_ = _catalog(cursor,self._engine,self._database)
                    if current != self._tables:
                        raise LiveError("当前表结构已变化，请重新连接数据库。")
                    candidates = [(n,t) for n,t in enumerate(self._tables) if t.fields]
                    empty = []
                    for pos in range(0,len(candidates),24):
                        check()
                        batch = candidates[pos:pos+24]
                        queries = []
                        for _,t in batch:
                            name = f"{q}{t.schema}{q}.{q}{t.name}{q}"
                            source = name if mysql else "ONLY " + name
                            queries.append(f"EXISTS(SELECT 1 FROM {source} LIMIT 1)")
                        cursor.execute("SELECT " + ",".join(queries))
                        flags = cursor.fetchone()
                        empty.extend(i for (i,_),flag in zip(batch,flags,strict=True) if flag in (False,0))
                    return empty

    def page(self, index: int, page: int):
        with self._lock:
            if self._conn is None:
                raise LiveError("请先连接数据库。")
            if type(index) is not int or not 0 <= index < len(self._tables):
                raise LiveError("请选择当前数据库中的表。")
            if type(page) is not int or not 0 <= page < _MAX_PAGES:
                raise LiveError("页码超出可预览范围。")
            table = self._tables[index]
            result = dict(index=index, page=page, cols=table.cols, preview=[], more=False,
                          maxPages=_MAX_PAGES, pageSize=_PAGE, limitReached=False)
            if not table.fields:
                return result
            try:
                with self._sock.bounded(14, 16 * 1024**2):
                    with _readonly(self._conn, self._engine) as cursor:
                        # Never blindly reuse an earlier column list after a schema change.
                        check, _ = _catalog(cursor, self._engine, self._database, table)
                        if check != [table]:
                            raise LiveError("表结构或权限已变化，请重新连接数据库。")
                        rows = _query(cursor, self._engine, table, page)
                for row in rows[:_PAGE]:
                    result["preview"].append({
                        name: visible_value(name, value)
                        for (name, _), value in zip(table.fields, row, strict=True)
                    })
                result["more"] = len(rows) > _PAGE and page + 1 < _MAX_PAGES
                result["limitReached"] = len(rows) > _PAGE and page + 1 == _MAX_PAGES
                return result
            except LiveError:
                self.close()
                raise
            except Exception:
                self.close()
                raise LiveError("读取失败或超时。已关闭数据库通道，请核对权限后重新连接。") from None

    def close(self):
        with self._lock:
            conn, sock = self._conn, self._sock
            self._conn = self._sock = None
            self._tables = ()
            self._database = self._engine = ""
            if conn is not None:
                with suppress(Exception):
                    conn.close()
            if sock is not None:
                sock.close()

