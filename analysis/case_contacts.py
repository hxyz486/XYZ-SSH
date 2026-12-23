"""Read-only business checks for Web 17–25, scoped to the exercise's file tree.

Never run SQL or PHP. The public question supplies a phone number as a lookup
clue. Keep only its digest here. Only a single contact in that device's book
can contribute a phone number. Never inspect invitation fields.
"""
from __future__ import annotations

from collections import Counter
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import gzip
import hashlib
import ipaddress
import posixpath as pp
import re
import time
import zlib

from records import be, innodb
from samples import (_CREATE, _INSERT, _LITERAL, _VAL, _columns, _identifier, _literal,
                     _space, _statements, _Unsupported)
from visibility import visible_value


MIB = 1024**2
PAGE = 16384
DB = 'www_honglian7001'
BASE = '/www/server/data/' + DB
BACKUPS = '/www/backup/database'
LOG = '/www/wwwlogs/www.honglian7001.com.log'
BACKUP_NAME = re.compile(DB + r'(?:_\d{8}_\d{6})?\.sql(?:\.gz)?', re.I)
CLUE = 'eb882a0e7f0fd51d1e44e21e9fc978db4d34ac9eeeb1877a947c911303704ffa'
BEIJING = timezone(timedelta(hours=8))
SCHEMAS = {
    'app_admin': 'id nickname name password thumb create_time update_time login_time login_ip admin_cate_id',
    'app_admin_menu': ('id name module controller function parameter description is_display type pid '
                       'create_time update_time icon is_open orders'),
    'app_admin_log': 'id admin_menu_id admin_id ip operation_id create_time',
    'app_user': 'id name ip login_time clientid code ipdizhi mapx mapy',
    'app_mobile': 'id userid username umobile addtime',
}
NEEDED = {
    'app_admin': ('id', 'nickname', 'name', 'create_time'),
    'app_admin_menu': ('id', 'name', 'controller', 'function'),
    'app_admin_log': ('admin_menu_id', 'admin_id'),
    'app_user': ('id', 'name', 'ip', 'login_time'),
    'app_mobile': ('userid', 'username', 'umobile', 'addtime'),
}
QUESTIONS = {
    17: '最早创建的管理员账号是什么？',
    18: '线索手机号对应的设备最后登录 IP 是什么？',
    19: '后台共获取多少条设备记录？',
    20: '与该设备同 IP、同秒上传的手机型号是什么？',
    21: '该设备通讯录中“许总”的手机号码是什么？',
    22: '服务器最早的设备与通讯录记录是什么时间？',
    24: '后台共获取多少条通讯录记录？',
    25: '登录后台次数最多的管理员昵称是什么？',
}


def _allowed(tree, path):
    scope = getattr(tree, 'scope', '/')
    return (scope == '/' or path == scope or path.startswith(scope + '/')) and (
        not hasattr(tree, 'allowed') or tree.allowed(path))


def _check(tree):
    if hasattr(tree, 'check'):
        tree.check()


def _size(tree, path):
    if not _allowed(tree, path):
        return 0
    try:
        return tree.size(path) if tree.exists(path) else 0
    except (ValueError, OSError, KeyError):
        return 0


def _fits(tree, size, cap=96*MIB, reserve=0):
    return (0 < size <= min(cap, getattr(tree, 'maxfile', cap)) and
            getattr(tree, 'bytes', 0) + size + reserve <= getattr(tree, 'limit', 192*MIB))


def _stamp(ts):
    return datetime.fromtimestamp(ts, BEIJING).strftime('%Y-%m-%d %H:%M:%S')


def _text(field, raw):
    if isinstance(raw, bytes):
        raw = raw.decode('utf-8', 'replace')
    if not raw or not re.fullmatch(r'[\w .;@\-]{1,40}', raw):
        return ''
    return visible_value(field, raw) or ''


def _integer(raw):
    if not raw:
        return 0
    if isinstance(raw, bytes):
        raw = raw.strip(b"'\"")
        if not raw.isdigit() or len(raw) > 10:
            return 0
    return int(raw)


def _number(raw):
    if isinstance(raw, bytes):
        raw = raw.decode('ascii', 'replace')
    normalized = re.sub(r'[ \t-]', '', raw or '')
    return normalized if re.fullmatch(r'1[3-9][0-9]{9}', normalized) else ''


@dataclass
class _Facts:
    source: str
    counts: dict = field(default_factory=dict)
    projected: set = field(default_factory=set)
    admins: dict = field(default_factory=dict)
    menus: set = field(default_factory=set)
    actions: Counter = field(default_factory=Counter)
    ids: set = field(default_factory=set)
    users: list = field(default_factory=list)
    first: dict = field(default_factory=dict)
    invalid: Counter = field(default_factory=Counter)
    book: int = 0
    matches: list = field(default_factory=list)
    completed: str = ''

    def event(self, table, ts):
        # The exercise uses 32-bit Unix seconds. Exclude zeroes, small IDs and
        # values outside the period supported by the deployed application.
        if not 946684800 <= ts < 2147483648:
            self.invalid[table] += 1
            return False
        if ts < self.first.get(table, 2147483648):
            self.first[table] = ts
        return True

    def admin(self, ident, name, nick, created):
        if not ident or ident in self.admins or len(self.admins) >= 50000:
            raise ValueError('admin mapping')
        self.admins[ident] = (created, _text('name', name), _text('nickname', nick))
        self.event('app_admin', created)

    def device(self, ident, name, address, stamp):
        if not 0 < ident <= 4294967295 or ident in self.ids or len(self.ids) >= 200000:
            raise ValueError('device id')
        self.ids.add(ident)
        self.event('app_user', stamp)
        number = _number(name)
        if number and hashlib.sha256(number.encode('ascii')).hexdigest() == CLUE:
            try:
                address = address.decode('ascii') if isinstance(address, bytes) else address
                ip = str(ipaddress.ip_address(address)) if re.fullmatch(r'[a-fA-F0-9:.]{2,45}', address) else ''
            except (ValueError, TypeError):
                ip = ''
            if len(self.users) >= 1024:
                raise ValueError('device mapping')
            self.users.append((stamp, ident, ip))

    def target(self):
        if not self.users or any(ts < 946684800 or ts >= 2147483648 for ts, *_ in self.users):
            return None
        latest = max(r[0] for r in self.users)
        hits = [r for r in self.users if r[0] == latest]
        return hits[0] if len(hits) == 1 else None

    def contact(self, name, value):
        self.book += 1
        if name in ('许总', '许总'.encode()) and len(self.matches) < 2:
            self.matches.append(_number(value))


def _row_int(page, start):
    if start + 4 > PAGE - 8:
        raise ValueError('integer boundary')
    return be(page, start, 4) ^ 0x80000000


def _lengths(page, offset, bits):
    """COMPACT stores non-null variable lengths backwards before one null byte."""
    null = page[offset-6]
    cursor = offset-7
    sizes = []
    for bit in bits:
        if null & bit:
            sizes.append(0)
            continue
        size = page[cursor]
        cursor -= 1
        if size & 128:
            if size & 64:
                raise ValueError('external field')
            size = (size & 63)*256 + page[cursor]
            cursor -= 1
        if size > 765 or cursor < 119:
            raise ValueError('length')
        sizes.append(size)
    if offset + 17 + sum(sizes) > PAGE - 8:
        raise ValueError('record boundary')
    return sizes


def _physical_row(facts, table, page, off, target):
    start = off + 17  # int primary key, DB_TRX_ID, DB_ROLL_PTR
    if start >= PAGE-8:
        raise ValueError('record')
    null = page[off-6]
    if table == 'app_mobile':
        if not null and (page[off-7] | page[off-8] | page[off-9]) < 128:
            u, n, p = page[off-7], page[off-8], page[off-9]
        else:
            u, n, p = _lengths(page, off, (1, 2, 4))
        end = start + u + n + p
        facts.event(table, 0 if null & 8 else _row_int(page, end))
        if target and page[start:start+u] == target:
            facts.contact(page[start+u:start+u+n], page[start+u+n:end])
    elif table == 'app_user':
        n, ip = _lengths(page, off, (1, 2))
        end = start + n + ip
        facts.device(be(page, off, 4), page[start:start+n], page[start+n:end],
                     0 if null & 4 else _row_int(page, end))
    elif table == 'app_admin':
        # Skip the protected column by length only.
        nick, name, skip = _lengths(page, off, (1, 0, 0))
        end = start + nick + name
        facts.admin(_row_int(page, off), page[start+nick:end], page[start:start+nick],
                    _row_int(page, end+skip+4))
    elif table == 'app_admin_log':
        if len(facts.actions) >= 100000:
            raise ValueError('too many log groups')
        facts.actions[_row_int(page, start), _row_int(page, start+4)] += 1
    elif table == 'app_admin_menu':
        fields = ('管理员登录'.encode(), b'admin', b'common', b'login')
        if (page.startswith(b''.join(fields), start)
                and list(page[off-10:off-6][::-1]) == [len(f) for f in fields]):
            facts.menus.add(_row_int(page, off))


class _Snapshot:
    """Let records.innodb and the projection read the same in-memory SFTP copy."""
    def __init__(self, tree, stream, size, path):
        self.tree, self.stream, self.length, self.path = tree, stream, size, path

    def size(self, path):
        return self.length

    def open(self, path):
        return nullcontext(self.stream)

    def exists(self, path):
        return path == self.path[:-4] + '.frm' and _size(self.tree, path) > 0

    def read(self, path, cap):
        return self.tree.read(path, cap)


def _project_physical(tree, stream, size, table, facts, expected):
    stream.seek(0)
    index = None
    count = 0
    row = facts.target()
    target = str(row[1]).encode('ascii') if row else None
    for n in range(size // PAGE):
        if n % 32 == 0:
            _check(tree)
        page = stream.read(PAGE)
        if len(page) != PAGE:
            raise ValueError('short page')
        if be(page, 24, 2) != 0x45bf or be(page, 4, 4) != n:
            continue
        if index is None:
            index = be(page, 66, 8)
        if be(page, 66, 8) != index or be(page, 64, 2):
            continue
        if not be(page, 42, 2) & 0x8000:
            raise ValueError('non-compact')
        off = 99
        for _ in range(be(page, 54, 2)):
            off = (off + be(page, off-2, 2)) % PAGE
            if not 126 <= off < PAGE-8 or page[off-3] & 7:
                raise ValueError('record chain')
            if page[off-5] & 32:
                continue
            count += 1
            _physical_row(facts, table, page, off, target)
        if (off + be(page, off-2, 2)) % PAGE != 112:
            raise ValueError('record end')
    if count != expected:
        raise ValueError('row count')


def _physical(tree, table, existing, facts):
    path = BASE + '/' + table + '.ibd'
    if not _allowed(tree, path):
        return
    if existing and type(existing.get('rows')) is int:
        facts.counts[table] = existing['rows']
    size = _size(tree, path)
    if not _fits(tree, size, reserve=100000) or size % PAGE:
        return
    with tree.open(path) as stream:
        row = innodb(_Snapshot(tree, stream, size, path), path, [size])
        if row['rows'] is None:
            return
        facts.counts[table] = row['rows']
        if existing is not None:
            existing.update(rows=row['rows'], cols=row['cols'], note=row['note'])
        names = SCHEMAS[table].split()
        if row['cols'] != names and not (table == 'app_admin' and row['cols'] == names + ['pay_num']):
            return
        _project_physical(tree, stream, size, table, facts, row['rows'])
        facts.projected.add(table)



@lru_cache(maxsize=16)
def _tuple(width):
    return re.compile(rb'\(\s*' + rb'\s*,\s*'.join([rb'(' + _LITERAL + rb')'] * width)
                      + rb'\s*\)\s*([,;])\s*', re.S | re.I)


def _sql_rows(tree, statement, start, table, cols, facts, book_only):
    names = {key: i+1 for i, key in enumerate(cols)}
    if not all(key in names for key in NEEDED[table]) or len(cols) > 64:
        raise ValueError('unsupported columns')
    pattern = _tuple(len(cols))
    found = facts.target()
    target = str(found[1]).encode('ascii') if found else None
    count = 0
    while start < len(statement):
        row = pattern.match(statement, start)
        if not row:
            raise ValueError('tuple')
        start = row.end()
        count += 1
        if count % 16384 == 0:
            _check(tree)
        if table == 'app_mobile':
            if not book_only:
                facts.event(table, _integer(row[names['addtime']]))
            elif row[names['userid']].strip(b"'\"") == target:
                facts.contact(_literal(row[names['username']]), _literal(row[names['umobile']]))
        elif table == 'app_user':
            facts.device(_integer(row[names['id']]), _literal(row[names['name']]),
                         _literal(row[names['ip']]), _integer(row[names['login_time']]))
        elif table == 'app_admin':
            facts.admin(_integer(row[names['id']]), _literal(row[names['name']]),
                        _literal(row[names['nickname']]), _integer(row[names['create_time']]))
        elif table == 'app_admin_menu':
            if (_literal(row[names['name']]) == '管理员登录'
                    and _literal(row[names['controller']]) == 'common'
                    and _literal(row[names['function']]) == 'login'):
                facts.menus.add(_integer(row[names['id']]))
        elif table == 'app_admin_log':
            key = (_integer(row[names['admin_menu_id']]), _integer(row[names['admin_id']]))
            if len(facts.actions) >= 100000:
                raise ValueError('too many log groups')
            facts.actions[key] += 1
        if row[len(cols)+1] == b';':
            if start != len(statement):
                raise ValueError('unexpected end')
            if not book_only:
                facts.counts[table] = facts.counts.get(table, 0) + count
            return
    raise ValueError('unterminated tuple')


def _dump_lines(tree, stream, facts):
    """Bound decompression and statement size independently of SFTP byte limits."""
    total = 0
    pending = bytearray()
    while True:
        _check(tree)
        line = stream.readline(16*MIB + 1)
        if not line:
            if pending:
                raise ValueError('short dump')
            return
        total += len(line)
        if len(line) + len(pending) > 16*MIB or total > 96*MIB:
            raise ValueError('dump limit')
        if total == len(line):
            line = line.removeprefix(b'\xef\xbb\xbf')
        if not pending:
            s = line.strip()
            if not s:
                continue
            if s.startswith((b'--', b'#')):
                stamp = re.fullmatch(rb'-- Dump completed on (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)', s)
                if stamp:
                    facts.completed = datetime.fromisoformat(stamp[1].decode()).isoformat(sep=' ')
                continue
        pending.extend(line)
        if line.rstrip().endswith(b';'):
            data = bytes(pending)
            pending.clear()
            for _, statement in _statements(data, time.monotonic()+8, lambda: _check(tree)):
                yield statement


def _scan_dump(tree, stream, facts, book_only=False):
    schemas = {}
    for s in _dump_lines(tree, stream, facts):
        create = _CREATE.match(s)
        if create:
            name = _identifier(create[1]).lower()
            if name in NEEDED:
                if name in schemas:
                    raise ValueError('duplicate table')
                schemas[name] = tuple(k.lower() for k in _columns(s, create.end(), True)[0])
                if all(field in schemas[name] for field in NEEDED[name]):
                    facts.counts.setdefault(name, 0)
            continue
        insert = _INSERT.match(s)
        if not insert:
            if re.match(rb'(?:LOCK\s+TABLES|UNLOCK\s+TABLES)\b', s, re.I):
                continue
            if re.match(rb'DROP\s+TABLE\b', s, re.I):
                if any(re.search(rb'\b' + t.encode() + rb'\b', s, re.I) for t in schemas):
                    raise ValueError('table dropped')
                continue
            if re.fullmatch(rb'SET\s+[^;]+;', s, re.I) and not re.search(
                    rb'NO_BACKSLASH_ESCAPES|ANSI_QUOTES', s, re.I):
                continue
            raise ValueError('unsupported statement')
        table = _identifier(insert[1]).lower()
        if table not in NEEDED or book_only and table != 'app_mobile':
            continue
        if not re.match(rb'INSERT\s+INTO\b', s, re.I):
            raise ValueError('replace or ignore not supported')
        pos = _space(s, insert.end())
        cols = schemas.get(table, ())
        if s[pos:pos+1] == b'(':
            explicit, pos = _columns(s, pos, False)
            explicit = tuple(c.lower() for c in explicit)
            if cols and not set(explicit).issubset(cols):
                raise ValueError('invalid columns')
            cols = explicit
        values = _VAL.match(s, pos)
        if not values:
            raise ValueError('missing values')
        _sql_rows(tree, s, values.end(), table, cols, facts, book_only)


def _backup(tree, path):
    result = _Facts(path)
    with tree.open(path) as source:
        # In mysqldump app_mobile can precede app_user. Revisit the same local
        # snapshot only if the clue was present to avoid saving unrelated phones.
        for book_only in (False, True):
            if book_only:
                if not result.target() or not result.counts.get('app_mobile'):
                    break
                source.seek(0)
            context = gzip.GzipFile(fileobj=source) if path.lower().endswith('.gz') else nullcontext(source)
            with context as stream:
                _scan_dump(tree, stream, result, book_only)
    result.projected.update(result.counts)
    return result



_ACCESS = re.compile(
    rb'^([a-fA-F0-9:.]{2,45}) [^ ]+ [^ ]+ \[(\d\d)/([A-Za-z]{3})/(\d{4}):(\d\d):(\d\d):(\d\d) '
    rb'([+-])(\d\d)(\d\d)\] "POST /api/uploads/api(?:\?[^ "\r\n]{0,512})? HTTP/[0-9.]+" '
    rb'2\d\d (?:\d+|-) "[^"\r\n]*" "([^"\r\n]{1,1400})"')
_MODEL = re.compile(rb'Android [\d.]+;\s*(?:[A-Za-z]{2}[-_][A-Za-z]{2};\s*)?'
                    rb'([A-Za-z0-9][A-Za-z0-9 _.+-]{0,32}) Build/')
_MONTHS = b'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()


def _device_model(tree, row):
    if not row or not row[2] or not _fits(tree, _size(tree, LOG), 8*MIB):
        return None
    found = []
    with tree.open(LOG) as log:
        for n, line in enumerate(log, 1):
            if n % 2048 == 0:
                _check(tree)
            if len(line) > 16384:
                continue
            m = _ACCESS.match(line)
            if not m:
                continue
            try:
                if str(ipaddress.ip_address(m[1].decode('ascii'))) != row[2]:
                    continue
                zone = timedelta(hours=int(m[9]), minutes=int(m[10]))
                tz = timezone(-zone if m[8] == b'-' else zone)
                when = datetime(int(m[4]), 1+_MONTHS.index(m[3]), int(m[2]),
                                int(m[5]), int(m[6]), int(m[7]), tzinfo=tz)
            except ValueError:
                continue
            if int(when.timestamp()) != row[0]:
                continue
            model = _MODEL.search(m[11])
            found.append((n, visible_value('model', model[1].decode('ascii')) if model else ''))
            if len(found) > 1:
                return None
    return found[0] if found and found[0][1] else None


def _path(facts, table):
    return (BASE + '/' + table + '.ibd') if facts.source == BASE else facts.source


def _origin(facts):
    if facts.source == BASE:
        return 'InnoDB 物理页，未重放事务日志。'
    return ('SQL 备份' + ('完成于 ' + facts.completed + '（未标时区）' if facts.completed else '（时间未核实）')
            + '。')


def _questions(tree, physical, backup):
    results = {}

    def add(num, answer, facts, table, detail, confirmed=True, path=None):
        results[num] = dict(q=f'Web {num} · {QUESTIONS[num]}', a=str(answer),
                            path=path or _path(facts, table), method=_origin(facts) + detail,
                            sensitive=num in {17, 18, 20, 21, 25},
                            status='已核实' if confirmed else '待复核')

    for num, table in ((19, 'app_user'), (24, 'app_mobile')):
        primary = physical.counts.get(table)
        saved = backup.counts.get(table)
        if primary is not None:
            extra = ''
            if saved is not None:
                extra = (f'另核对 {pp.basename(backup.source)}，备份有 {saved:,} 条 INSERT 记录。'
                         + (f'备份完成于 {backup.completed}（未标时区）。' if backup.completed else ''))
            add(num, primary, physical, table,
                f'{table} 聚簇索引叶页中未标记删除的记录数，未按内容去重。' + extra)
        elif saved is not None:
            add(num, f'备份 {saved:,} 条', backup, table,
                f'{table} 按 INSERT 元组计数。未核实对应物理页的活跃记录数。', False)

    admin = physical if physical.admins else backup
    if admin.admins:
        first = admin.first.get('app_admin')
        hits = [a for a in admin.admins.values() if a[0] == first]
        if len(hits) == 1 and hits[0][1] and not admin.invalid['app_admin']:
            add(17, hits[0][1], admin, 'app_admin',
                f'app_admin.create_time 最小值对应唯一的 name，创建于 {_stamp(first)}（北京时间）。')
        else:
            add(17, '未确认', admin, 'app_admin', '创建时间缺失、异常或最早时间并列。', False)

    device = physical if physical.first.get('app_user') else backup
    target = device.target()
    if target:
        stamp, ident, ip = target
        evidence = (f'按指定手机号摘要精确匹配 app_user.name，取最大 login_time，设备 ID {ident}，'
                    f'北京时间 {_stamp(stamp)}。')
        add(18, ip or '未确认', device, 'app_user', evidence + '记录无法独立证明使用者身份。', bool(ip))
        try:
            model = _device_model(tree, target)
        except (OSError, KeyError, ValueError):
            model = None
        if model:
            add(20, model[1], device, 'app_user',
                evidence + f'站点日志第 {model[0]} 行为同 IP、同秒、成功的 POST /api/uploads/api。'
                '取 User-Agent 中 Build 前的机型，客户端自报信息仅供关联。', path=LOG)
        else:
            add(20, '未确认', device, 'app_user', evidence + '当前范围未核实唯一的同秒上传请求和机型。', False)
        if 'app_mobile' in device.projected:
            why = (f'按设备 ID {ident} 关联 app_mobile.userid，找到 {device.book:,} 条记录，'
                   '仅匹配 username 完全等于“许总”的行，去除号码空格和连字符。')
            if len(device.matches) == 1 and device.matches[0]:
                add(21, device.matches[0], device, 'app_mobile', why + '唯一命中，未认定联系人真实身份。')
            else:
                add(21, '未确认', device, 'app_mobile', why + '未核实唯一有效号码。', False)
        elif 'app_mobile' in device.counts:
            add(21, '未确认', device, 'app_mobile', '仅核实记录计数。读取范围或表结构不足以核对联系人。', False)
    elif device.users:
        add(18, '未确认', device, 'app_user', '线索手机号对应的时间异常或最后登录时间并列。', False)

    events = physical if physical.first.get('app_user') or physical.first.get('app_mobile') else backup
    available = [k for k in ('app_user', 'app_mobile') if k in events.first]
    if available:
        detail = '，'.join(f'{k} 最早为 {_stamp(events.first[k])}' for k in available)
        invalid = sum(events.invalid[k] for k in available)
        table = min(available, key=events.first.get)
        add(22, _stamp(events.first[table]) + '（北京时间）', events, table,
            detail + '。取 login_time 和 addtime 的最早有效 Unix 秒数。'
            f'排除 {invalid} 条时间缺失或超出 2000 年至有符号 32 位上限的记录，仅反映所见数据。',
            len(available) == 2)

    for source in (physical, backup):
        if not source.admins or not source.actions or len(source.menus) != 1:
            continue
        menu = next(iter(source.menus))
        top = Counter({uid: n for (mid, uid), n in source.actions.items() if mid == menu}).most_common(2)
        if not top:
            continue
        uid, count = top[0]
        nick = source.admins.get(uid, (0, '', ''))[2]
        note = (f'app_admin_menu 中“管理员登录”对应菜单 {menu}，按 app_admin_log.admin_id 统计该菜单，'
                '关联 app_admin.nickname。仅覆盖现存日志。')
        if nick and (len(top) == 1 or count > top[1][1]):
            add(25, nick, source, 'app_admin_log', note + f'最高 {count} 次。')
        else:
            add(25, '未确认', source, 'app_admin_log', note + '第一名并列或昵称未核实。', False)
        break
    return [results[key] for key in sorted(results)]


def _backup_path(tree, report):
    candidates = set()
    scope = getattr(tree, 'scope', '/')
    if pp.dirname(scope) == BACKUPS and BACKUP_NAME.fullmatch(pp.basename(scope)):
        candidates.add(scope)
    for db in report.get('databases', ()):
        path = db.get('path', '')
        if pp.dirname(path) == BACKUPS and BACKUP_NAME.fullmatch(pp.basename(path)) and _allowed(tree, path):
            candidates.add(path)
    if not candidates and _allowed(tree, BACKUPS):
        try:
            if tree.exists(BACKUPS):
                candidates.update(path for path in tree.files(BACKUPS)
                                  if pp.dirname(path) == BACKUPS and BACKUP_NAME.fullmatch(pp.basename(path)))
        except (OSError, KeyError, ValueError, AttributeError):
            pass
    return max(candidates, default='')


def enrich_contacts(tree, report):
    """Append supported, evidence-backed findings once. SSH cancellation propagates."""
    if report.get('mode') == 'quick':
        return report
    existing = {tab.get('path'): tab for db in report.get('databases', ())
                if db.get('engine') == 'InnoDB' for tab in db.get('tables', ())}
    physical = _Facts(BASE)
    for table in SCHEMAS:
        path = BASE + '/' + table + '.ibd'
        try:
            _physical(tree, table, existing.get(path), physical)
        except (OSError, KeyError, ValueError, IndexError, OverflowError):
            # A damaged record must never produce a conclusion based on the
            # partial group. Independent chain counts may still be available.
            physical.first.pop(table, None)
            physical.invalid.pop(table, None)
            if table == 'app_admin':
                physical.admins.clear()
            elif table == 'app_admin_log':
                physical.actions.clear()
            elif table == 'app_admin_menu':
                physical.menus.clear()
            elif table == 'app_user':
                physical.users.clear()
            elif table == 'app_mobile':
                physical.book = 0
                physical.matches.clear()
            report.setdefault('warnings', []).append(f'{table} 字段未完整核实，已跳过相关业务关联。')
    path = _backup_path(tree, report)
    backup = _Facts(path)
    if path and _fits(tree, _size(tree, path)):
        try:
            backup = _backup(tree, path)
        except (OSError, KeyError, ValueError, IndexError, EOFError, OverflowError, zlib.error, _Unsupported):
            report.setdefault('warnings', []).append('Web 备份的 SQL 结构、压缩流或读取范围未能完整核实。')
    if not physical.counts and not backup.counts:
        return report
    questions = report.setdefault('questions', [])
    known = {q.get('q') for q in questions}
    questions.extend(q for q in _questions(tree, physical, backup) if q['q'] not in known)
    return report

