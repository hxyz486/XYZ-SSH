"""On-demand, read-only business rows from an SFTP SQLite file or SQL dump."""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from functools import lru_cache
import gzip
import posixpath as pp
import re
import sqlite3
import time
import zlib

from visibility import protected_column, protected_table, visible_value


FILE_LIMIT = 96 * 1024**2
STATEMENT_LIMIT = 16 * 1024**2
PAGE_SIZE = 50
SQL_PAGES = 100_000
SQLITE_PAGES = 1_000_000
MAX_COLS = 512
MAX_RESULT = 4 * 1024**2
SQLITE_NOTE = 'SQLite 主文件的内存副本，未合并 WAL，按当前表扫描顺序分页。'
SQL_NOTE = '按 SQL 备份中 INSERT / REPLACE 的记录顺序分页，未执行备份语句。'


class _Unsupported(Exception):
    """Only fixed, non-sensitive reasons may be returned to the caller."""


def _project(cols, result, projection=None):
    if not cols or len(cols) > MAX_COLS or len({n.casefold() for n in cols}) != len(cols):
        raise _Unsupported('字段数量超限或字段名重复，无法确认列映射。')
    result['hiddenCols'] = [name for name in cols if protected_column(name)]
    result['cols'] = [name for name in cols if name not in result['hiddenCols']
                      and (projection is None or name in projection)]
    if not result['cols']:
        raise _Unsupported('当前表没有可展示的业务字段。')


def _check_name(name):
    if not isinstance(name, str) or not name.strip() or len(name) > 160 or re.search(r'[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069\ud800-\udfff]', name):
        raise _Unsupported('存在不支持的表名或字段名，已跳过。')
    return name


def _quoted(name):
    return '"' + _check_name(name).replace('"', '""') + '"'


def _sqlite_rows(data, table, result, stop=None, projection=None, *, stream=False):
    if len(data) < 100 or data[:16] != b'SQLite format 3\0':
        raise _Unsupported('无法识别 SQLite 主文件。')
    # A private, detached main file may announce WAL mode in the two header bytes.
    if data[18:20] == b'\x02\x02':
        data = data[:18] + b'\x01\x01' + data[20:]
    con = sqlite3.connect(':memory:', timeout=0.5, cached_statements=0)
    try:
        con.deserialize(data)
        con.execute('PRAGMA trusted_schema=OFF')
        con.execute('PRAGMA query_only=ON')
        con.execute('PRAGMA temp_store=MEMORY')
        con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 8 * 1024**2)
        con.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 128 * 1024)
        con.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        deadline = time.monotonic() + (600 if stream else 2.5)
        con.set_progress_handler(lambda: int(time.monotonic() >= deadline or bool(stop and stop.is_set())), 1000)
        # Exclude views, virtual tables, their shadow tables, generated columns
        # and internal metadata. Never trust column names from a former report.
        if (table.lower().startswith('sqlite_') or not con.execute(
                "SELECT 1 FROM pragma_table_list WHERE schema='main' AND type='table' AND name=?",
                (table,)).fetchone()):
            raise _Unsupported('当前主文件中没有对应的普通数据表。')
        info = con.execute("SELECT name, hidden FROM pragma_table_xinfo(?, 'main')", (table,)).fetchall()
        names = [_check_name(n) for n, flag in info if flag == 0]
        _project(names, result, projection)
        approved = frozenset(result['cols'])
        base = ' FROM main.' + _quoted(table) + ' NOT INDEXED'
        count = con.execute('SELECT count(*)' + base).fetchone()[0]
        result['totalRows'] = count
        result['maxPages'] = min(SQLITE_PAGES, (count + PAGE_SIZE - 1) // PAGE_SIZE)

        def authorize(action, first, second, database, origin):
            if action == sqlite3.SQLITE_SELECT and origin is None:
                return sqlite3.SQLITE_OK
            if (action == sqlite3.SQLITE_READ and database == 'main' and origin is None
                    and first == table and second in approved):
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY

        con.set_authorizer(authorize)
        columns = ','.join(_quoted(key) for key in result['cols'])
        sql = 'SELECT ' + columns + base + ' LIMIT ? OFFSET ?'
        query = con.execute(sql, (-1 if stream else PAGE_SIZE+1, result['page'] * PAGE_SIZE))
        if stream:
            yield result['cols']
        used = 0
        for n,row in enumerate(query):
            if not stream and n == PAGE_SIZE:
                result['more'] = True
                break
            values = {col: visible_value(col, val) for col, val in zip(result['cols'], row, strict=True)}
            used += sum(len(x or '') for x in values.values())
            if not stream and used > MAX_RESULT:
                raise _Unsupported('单页内容超出显示上限。')
            yield values
        result['note'] = SQLITE_NOTE
    finally:
        con.close()


# Deliberately narrow grammar. Full literal boundaries are validated before
# mapping fields. No SQL dump is ever submitted to a database connection.
_SINGLE = rb"'(?:[^'\\]++|''|\\.)*+'"
_DOUBLE = rb'"(?:[^"\\]++|""|\\.)*+"'
_BACKTICK = rb'\x60(?:[^\x60]++|\x60\x60)*+\x60'
_QUOTES = _SINGLE + b'|' + _DOUBLE + b'|' + _BACKTICK
_ID = rb'(?:\x60[^\x60]{1,480}\x60|"[^"]{1,480}"|\[[^\]]{1,480}\]|[\w$\x80-\xff]{1,480})'
# Stop at unquoted semicolons. Reject unhandled inline comments and ambiguous
# delimiters instead of trying to resynchronize on a possible data substring.
_STMT = re.compile(rb'(?:(?:' + _QUOTES + rb"""|[^'"\x60;#/-]++|/(?!\*)|-(?!-)))*+;""", re.S)
_WS = re.compile(rb'\s*')
_CREATE = re.compile(rb'CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(' + _ID + rb')(?=\s|\()', re.I)
# A common mysqldump preamble. Recognize only this metadata-only form and
# preserve the existing prohibition on changing databases after a table.
_DATABASE = re.compile(rb'CREATE\s+DATABASE\s+(?:/\*!\d+\s+IF\s+NOT\s+EXISTS\s*\*/\s*)?'
                       + _ID + rb'(?:\s+/\*!\d+\s+DEFAULT\s+CHARACTER\s+SET\s+\w+'
                       rb'(?:\s+COLLATE\s+\w+)?\s*\*/)?\s*;', re.I)
_INSERT = re.compile(rb'(?:INSERT(?:\s+IGNORE)?|REPLACE)\s+INTO\s+(' + _ID + rb')(?=\s|\()', re.I)
_ALTER = re.compile(rb'(?:ALTER|DROP|TRUNCATE)\s+TABLE\s+(?:IF\s+EXISTS\s+)?(' + _ID + rb')(?=\s|;)', re.I)
_HEADER_TOKEN = re.compile(rb'(?:' + _QUOTES + rb"""|[^'"\x60(),]++|[(),])""", re.S)
_COLUMN = re.compile(rb'(' + _ID + rb')\s+([a-z][a-z0-9_]*)\b', re.I)
_LITERAL = (rb'(?:' + _SINGLE + b'|' + _DOUBLE + rb"|NULL|TRUE|FALSE|0x[0-9a-f]++|x'[0-9a-f]*+'"
            rb"|[+-]?(?:\d++(?:\.\d*+)?|\.\d++)(?:[Ee][+-]?\d++)?)")
_VALUE = re.compile(rb'\s*(' + _LITERAL + rb')\s*([,)])', re.I | re.S)
_VAL = re.compile(rb'VALUES?\s*(?=\()', re.I)
_SKIP_DEFINITION = re.compile(rb'^(?:PRIMARY|FOREIGN|KEY|UNIQUE|CONSTRAINT|INDEX|CHECK|FULLTEXT|SPATIAL)\b', re.I)
_ESCAPES = re.compile(rb"\\(.)|(''|\"\")", re.S)
_UNESCAPE = {b'0': b'\x00', b't': b'\t', b'n': b'\n', b'r': b'\r', b'b': b'\b', b'Z': b'\x1a',
             b'\\': b'\\', b'"': b'"', b"'": b"'", b'%': b'\\%', b'_': b'\\_'}
_UNMAPPED = '无法可靠核对 SQL 字段顺序，未展示该页。'
_LIMIT = 'SQL 解析超出单次预览范围，请缩小备份范围。'


def _identifier(raw):
    if raw[:1] in (b'"', b'\x60', b'['):
        raw = raw[1:-1]
    return _check_name(raw.decode('utf-8'))


def _space(data, offset):
    return _WS.match(data, offset).end()


def _statements(data, deadline, check):
    pos = 3 if data.startswith(b'\xef\xbb\xbf') else 0
    size = len(data)
    while pos < size:
        check()
        if time.monotonic() > deadline:
            raise _Unsupported(_LIMIT)
        pos = _space(data, pos)
        if pos >= size:
            break
        if data.startswith((b'--', b'#'), pos):
            end = data.find(b'\n', pos)
            pos = size if end < 0 else end + 1
            continue
        if data.startswith(b'/*', pos):
            end = data.find(b'*/', pos + 2, pos + 128 * 1024)
            if end < 0:
                raise _Unsupported(_UNMAPPED)
            if data.startswith(b'/*!', pos):
                part = re.sub(rb'^/\*!\d*\s*', b'', data[pos:end]).strip()
                if not (re.fullmatch(rb'SET\s+[^;]+', part, re.I)
                        or re.fullmatch(rb'ALTER\s+TABLE\s+' + _ID + rb'\s+(?:DISABLE|ENABLE)\s+KEYS', part, re.I)):
                    raise _Unsupported(_UNMAPPED)
                if re.search(rb'NO_BACKSLASH_ESCAPES|ANSI_QUOTES', part, re.I):
                    raise _Unsupported(_UNMAPPED)
            pos = end + 2
            continue
        if data[pos] == 59:
            pos += 1
            continue
        found = _DATABASE.match(data, pos, min(size, pos+2048)) or _STMT.match(data, pos, min(size, pos + STATEMENT_LIMIT))
        if not found:
            raise _Unsupported('SQL 语句超限、未结束或使用了不支持的语法。')
        yield pos, found.group()
        pos = found.end()


def _columns(statement, pos, definitions):
    pos = _space(statement, pos)
    if statement[pos:pos + 1] != b'(':
        raise _Unsupported(_UNMAPPED)
    pos += 1
    start = pos
    depth = 1
    cols = []
    while pos < len(statement):
        token = _HEADER_TOKEN.match(statement, pos)
        if not token or pos > 256 * 1024:
            raise _Unsupported(_UNMAPPED)
        mark = statement[pos:pos + 1]
        if mark == b'(':
            depth += 1
        if mark == b')':
            depth -= 1
        if depth == 0 or (depth == 1 and mark == b','):
            cell = statement[start:pos].strip()
            if definitions:
                if not _SKIP_DEFINITION.match(cell):
                    col = _COLUMN.match(cell)
                    if not col or re.search(rb'\b(?:GENERATED|INVISIBLE)\b|\bAS\s*\(', cell, re.I):
                        raise _Unsupported(_UNMAPPED)
                    cols.append(_identifier(col[1]))
            elif re.fullmatch(_ID, cell):
                cols.append(_identifier(cell))
            else:
                raise _Unsupported(_UNMAPPED)
            if len(cols) > MAX_COLS:
                raise _Unsupported(_UNMAPPED)
            if depth == 0:
                if not cols or len({c.casefold() for c in cols}) != len(cols):
                    raise _Unsupported(_UNMAPPED)
                return cols, _space(statement, pos + 1)
            start = pos + 1
        pos = token.end()
    raise _Unsupported(_UNMAPPED)


def _literal(raw):
    if raw[:1] in (b"'", b'"'):
        quote = raw[:1]

        def unescape(match):
            if match[2]:
                return quote if match[2].startswith(quote) else match[2]
            if match[1] not in _UNESCAPE:
                raise _Unsupported('SQL 字符串使用了不支持的转义方式。')
            return _UNESCAPE[match[1]]

        value = _ESCAPES.sub(unescape, raw[1:-1]) if b'\\' in raw else raw[1:-1].replace(quote * 2, quote)
        try:
            return value.decode('utf-8')
        except UnicodeError:
            return '非 UTF-8 或二进制内容已省略'
    if raw.upper() == b'NULL':
        return None
    if raw[:2].lower() in (b'0x', b"x'"):
        return '二进制值已省略'
    return raw.decode('ascii')


@lru_cache(maxsize=32)
def _patterns(width):
    rest = str(width - 1).encode('ascii')
    row = rb'\(\s*' + _LITERAL + rb'(?:\s*,\s*' + _LITERAL + rb'){' + rest + rb'}\s*\)\s*'
    batch = rb'(?:' + row + rb',\s*){' + str(PAGE_SIZE - 1).encode('ascii') + rb'}' + row
    return tuple(re.compile(pattern + rb'([,;])\s*', re.S | re.I) for pattern in (batch, row))


@dataclass
class _Index:
    columns: tuple
    count: int
    # (first row, byte position in the snapshot, columns in this INSERT)
    blocks: list


def _index_values(statement, pos, origin, order, index, deadline, check):
    many, single = _patterns(len(order))
    order = tuple(order)
    while pos < len(statement):
        if len(index.blocks) % 64 == 0:
            check()
            if time.monotonic() >= deadline:
                raise _Unsupported(_LIMIT)
        if len(index.blocks) >= SQL_PAGES * 2 or index.count >= SQL_PAGES * PAGE_SIZE:
            raise _Unsupported(_LIMIT)
        index.blocks.append((index.count, origin + pos, order))
        group = many.match(statement, pos)
        if group:
            index.count += PAGE_SIZE
            pos = group.end()
        else:
            # Only the final short group of an INSERT may contain fewer rows.
            for _ in range(PAGE_SIZE):
                group = single.match(statement, pos)
                if not group:
                    raise _Unsupported(_UNMAPPED)
                pos = group.end()
                index.count += 1
                if group[1] == b';':
                    break
            else:
                raise _Unsupported(_UNMAPPED)
        if index.count > SQL_PAGES * PAGE_SIZE:
            raise _Unsupported(_LIMIT)
        if group[1] == b';':
            if pos != len(statement):
                raise _Unsupported(_UNMAPPED)
            return
    raise _Unsupported(_UNMAPPED)


def _values(data, index, result, projection=None):
    _project(index.columns, result, projection)
    result['totalRows'] = index.count
    offset = PAGE_SIZE * result['page']
    result['maxPages'] = (index.count + PAGE_SIZE - 1) // PAGE_SIZE
    result['more'] = index.count > offset + PAGE_SIZE
    result['note'] = SQL_NOTE + f'已核对 {index.count:,} 条记录。'
    if offset >= index.count:
        return
    approved = set(result['cols'])
    block = bisect_right(index.blocks, offset, key=lambda item: item[0]) - 1
    used = 0
    while block < len(index.blocks):
        first, pos, order = index.blocks[block]
        block += 1
        last = index.blocks[block][0] if block < len(index.blocks) else index.count
        for number in range(first, last):
            if number >= offset + PAGE_SIZE:
                return
            if data[pos:pos + 1] != b'(':
                raise _Unsupported(_UNMAPPED)
            pos += 1
            row = {}
            for n, key in enumerate(order):
                field = _VALUE.match(data, pos)
                if not field or (field[2] == b')') != (n + 1 == len(order)):
                    raise _Unsupported(_UNMAPPED)
                # Skip undisplayed fields by span. Never decode their payloads.
                if number >= offset and key in approved:
                    if field.end(1) - field.start(1) > 256 * 1024:
                        value = '单元格过大，已省略'
                    else:
                        value = visible_value(key, _literal(field[1]))
                    used += len(value or '')
                    if used > MAX_RESULT:
                        raise _Unsupported('单页内容超出显示上限。')
                    row[key] = value
                pos = field.end()
            if number >= offset:
                result['preview'].append({c: row.get(c, '（未提供）') for c in result['cols']})
            pos = _space(data, _space(data, pos) + 1)


def _sql_index(data, table, check):
    deadline = time.monotonic() + 12
    schema = None
    declared = False
    index = _Index((), 0, [])
    key = table.casefold()
    for origin, statement in _statements(data, deadline, check):
        if not schema and _DATABASE.fullmatch(statement):
            continue
        create = _CREATE.match(statement)
        if create:
            name = _identifier(create[1])
            if name.casefold() == key:
                if name != table or schema:
                    raise _Unsupported(_UNMAPPED)
                schema, after_schema = _columns(statement, create.end(), True)
                if re.search(rb'\bSELECT\b', statement[after_schema:], re.I):
                    raise _Unsupported(_UNMAPPED)
                declared = True
            continue
        alter = _ALTER.match(statement)
        if alter:
            if _identifier(alter[1]).casefold() == key:
                if not statement.upper().startswith(b'DROP') or schema:
                    raise _Unsupported('备份含表结构变更，未展示可能错位的记录。')
            continue
        insert = _INSERT.match(statement)
        if not insert:
            if schema and re.match(rb'USE\b', statement, re.I):
                raise _Unsupported('备份切换了数据库，无法确认同名表的字段顺序。')
            if re.match(rb'(?:USE|LOCK|UNLOCK|BEGIN|COMMIT|START|PRAGMA|SET)\b', statement, re.I):
                if re.search(rb'NO_BACKSLASH_ESCAPES|ANSI_QUOTES', statement, re.I):
                    raise _Unsupported(_UNMAPPED)
                continue
            raise _Unsupported('仅支持常规建表语句和字面量形式的 INSERT / REPLACE 备份。')
        name = _identifier(insert[1])
        if name.casefold() != key:
            continue
        if name != table:
            raise _Unsupported(_UNMAPPED)
        pos = _space(statement, insert.end())
        if statement[pos:pos + 1] == b'(':
            order, pos = _columns(statement, pos, False)
            if schema is None:
                schema = order
            if not set(order).issubset(schema):
                raise _Unsupported(_UNMAPPED)
        elif declared:
            order = schema
        else:
            raise _Unsupported('INSERT 省略了列名，且未找到可验证的 CREATE TABLE 定义。')
        marker = _VAL.match(statement, pos)
        if not marker:
            raise _Unsupported(_UNMAPPED)
        _index_values(statement, marker.end(), origin, order, index, deadline, check)
    if not schema:
        raise _Unsupported('未找到可验证的表定义或带列名的插入语句。')
    index.columns = tuple(schema)
    return index


def _sql_page(tree, path, table, result, check, projection=None):
    # Retain offsets on immutable, session-owned snapshots only. A live tree
    # has no digest and is reloaded every time. Never cache rendered rows.
    digest = getattr(tree, 'sourceSha256', '')
    cache = getattr(tree, '_sample_sql', None)
    stamp = (path, digest)
    immutable = isinstance(digest, str) and re.fullmatch(r'[a-fA-F0-9]{64}', digest)
    if immutable and cache and cache[0] == stamp:
        _, data, indexes = cache
    else:
        data = _load(tree, path, path.lower().endswith('.sql.gz'))
        indexes = {}
        if immutable:
            try:
                tree._sample_sql = stamp, data, indexes
            except AttributeError:
                pass
    if table not in indexes:
        index = _sql_index(data, table, check)
        if len(indexes) >= 12:
            indexes.pop(next(iter(indexes)))
        indexes[table] = index
    _values(data, indexes[table], result, projection)


def _load(tree, path, zipped):
    length = tree.size(path)
    if not 0 < length <= FILE_LIMIT:
        raise ValueError('文件为空或超过 96 MiB 读取上限。')
    with tree.open(path) as file:
        if zipped:
            with gzip.GzipFile(fileobj=file, mode='rb') as stream:
                data = stream.read(FILE_LIMIT + 1)
            if len(data) > FILE_LIMIT:
                raise _Unsupported('SQL 备份展开后超过 96 MiB。')
        else:
            data = file.read(length + 1)
            if len(data) != length:
                raise _Unsupported('读取期间文件长度改变，已停止预览。')
    return data


def page_file(tree, path: str, db: dict, index: int, page: int, *, projection=None) -> dict:
    """Read a page. An internal projection may only narrow the visible columns."""
    if (not isinstance(path, str) or not path.startswith('/') or pp.normpath(path) != path
            or path.startswith('//') or '\\' in path or '\0' in path
            or not isinstance(db, dict) or db.get('path', path) != path):
        raise ValueError('请选择报告中的原始数据文件。')
    engine = db.get('engine')
    if engine not in ('SQLite', 'SQL 备份'):
        raise ValueError('只支持 SQLite 主文件和 SQL 备份。')
    if engine == 'SQL 备份' and not path.lower().endswith(('.sql', '.sql.gz')):
        raise ValueError('请选择 SQL 或 SQL.GZ 备份。')
    if engine == 'SQLite' and not path.lower().endswith(('.sqlite', '.sqlite3', '.db', '.db3')):
        raise ValueError('请选择 SQLite 主文件。')
    tables = db.get('tables')
    if (not isinstance(tables, list) or type(index) is not int or not 0 <= index < len(tables)
            or not isinstance(tables[index], dict)):
        raise ValueError('请选择当前报告中的表。')
    limit = SQLITE_PAGES if engine == 'SQLite' else SQL_PAGES
    if type(page) is not int or not 0 <= page < limit:
        raise ValueError('页码超出可预览范围。')
    result = dict(index=index, page=page, cols=[], preview=[], more=False, note='', hiddenCols=[], maxPages=0)
    check = getattr(tree, 'check', lambda: None)
    check()
    try:
        table = _check_name(tables[index].get('name'))
        if protected_table(table):
            raise _Unsupported('该表可能包含认证材料或配置数据，已跳过明细。')
        if engine == 'SQLite':
            result['preview'] = list(_sqlite_rows(_load(tree, path, False), table, result, getattr(tree, 'stop', None), projection))
        else:
            _sql_page(tree, path, table, result, check, projection)
        if result['more'] and page + 1 == limit:
            result['more'] = False
            result['note'] += '已达到分页上限。'
        if result['hiddenCols']:
            result['note'] += '已隐藏 ' + str(len(result['hiddenCols'])) + ' 个认证相关字段。'
    except _Unsupported as exc:
        result.update(cols=[], preview=[], more=False, maxPages=0, note=str(exc))
    except (sqlite3.Error, UnicodeError, gzip.BadGzipFile, EOFError, zlib.error):
        result.update(cols=[], preview=[], more=False, maxPages=0, note='文件内容无法可靠解析或读取超时，已停止本页预览。')
    check()
    return result


def stream_table(tree, db, index, check):
    """Yield the verified projection then all rows, reusing one immutable file."""
    table = _check_name(db['tables'][index]['name'])
    if protected_table(table):
        raise _Unsupported('仅列结构')
    if db['engine'] == 'SQLite':
        yield from _sqlite_rows(tree.data, table, {'page':0}, tree.stop, stream=True)
        return
    page = 0
    while True:
        check()
        part = page_file(tree,tree.path,db,index,page)
        if not part['cols']:
            raise _Unsupported(part['note'])
        if page == 0:
            yield part['cols']
        yield from part['preview']
        if not part['more']:
            if page*PAGE_SIZE + len(part['preview']) != part.get('totalRows'):
                raise _Unsupported('记录数未通过核对')
            break
        page += 1
