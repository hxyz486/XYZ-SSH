"""Read-only checks for the shipping exercise. Never execute SQL or follow links."""
from collections import Counter
import datetime as dt
import posixpath as pp
import re
import struct
import zlib

MIB = 1024**2
SHIP = dt.date(2026, 11, 14)
MYSQL = '/var/lib/mysql'
NGINX = '/etc/nginx/sites-available/wh-promo.conf'
ENABLED = '/etc/nginx/sites-enabled/wh-promo.conf'
AUTH = '/var/log/auth.log'
TARGET = b'\x03wms\0\x0eoutbound_order\0'
# Five not-null fields: INT, VARCHAR(24), VARCHAR(16), INT, DATETIME(0).
LAYOUT = b'\x05\x03\x0f\x0f\x03\x12\x05\x60\x00\x40\x00\x00\x00'
LOGIN = re.compile(rb'^Nov +(13|14) ((?:[01]\d|2[0-3])):[0-5]\d:[0-5]\d \S+ sshd\[\d+\]: Accepted password for \S+ from \S+ port \d+ ssh2\s*$', re.M)


def read_all(tree, path, limit):
    if not tree.allowed(path) or not tree.exists(path) or tree.isdir(path):
        return b''
    size = tree.size(path)
    if size <= 0 or size > min(limit, tree.maxfile, tree.limit - tree.bytes):
        return b''
    data = tree.read(path, size)
    return data if len(data) == size else b''


def _row(data, p):
    if p + 6 > len(data) or data[p] & 31:
        raise ValueError('null column or short row')
    key = int.from_bytes(data[p+1:p+5], 'little')
    p += 5
    fields = []
    for limit in (96, 64):
        if p >= len(data) or not 0 < data[p] <= limit:
            raise ValueError('bad length')
        size = data[p]
        fields.append(data[p+1:p+1+size])
        p += 1 + size
    if p + 9 > len(data):
        raise ValueError('short datetime')
    v = int.from_bytes(data[p+4:p+9], 'big') - (1 << 39)
    if v < 0 or (v & 63) > 59 or ((v >> 6) & 63) > 59 or ((v >> 12) & 31) > 23:
        raise ValueError('bad time')
    year, month = divmod(v >> 22, 13)
    date = dt.date(year, month, (v >> 17) & 31)
    return (key, *fields, date), p + 9


def _changes(data):
    if len(data) < 13 or data[8:10] != b'\x02\0' or data[10] != 5 or any(b & 31 != 31 for b in data[11:13]):
        raise ValueError('requires full before and after images')
    p = 13
    while p < len(data):
        old, p = _row(data, p)
        new, p = _row(data, p)
        if old[:2] != new[:2] or old[3] != new[3]:
            raise ValueError('order identity or date changed')
        if old[3] == SHIP and old[2] != b'SELF' and new[2] == b'SELF':
            if not re.fullmatch(rb'[A-Z0-9_-]{1,16}', old[2]):
                raise ValueError('invalid warehouse')
            yield old[0], old[2].decode('ascii')


def parse_log(data, check=lambda: None):
    """Parse the known MySQL 8 schema. Emit only XID-committed transitions."""
    if not data.startswith(b'\xfebin') or len(data) < 27:
        raise ValueError('header')
    pos = 4
    tables, pending, committed = set(), [], []
    while pos < len(data):
        check()
        if pos + 23 > len(data):
            raise ValueError('short event')
        _, kind, _, size, end, _ = struct.unpack_from('<IBIIIH', data, pos)
        if size < 23 or end != pos+size or end > len(data):
            raise ValueError('event boundary')
        if pos == 4 and (kind != 15 or data[end-5] != 1):
            raise ValueError('missing CRC32 format')
        if zlib.crc32(data[pos:end-4]) != int.from_bytes(data[end-4:end], 'little'):
            raise ValueError('CRC32')
        body = data[pos+19:end-4]
        table = body[:6]
        if kind == 19:
            tables.discard(table)
            if body[8:].startswith(TARGET):
                if not body[8+len(TARGET):].startswith(LAYOUT):
                    raise ValueError('unexpected table definition')
                tables.add(table)
        elif kind == 31 and table in tables:
            pending.extend((key, wh, pos) for key, wh in _changes(body))
        elif kind == 16:
            if len(body) != 8:
                raise ValueError('XID')
            committed.extend(pending)
            pending.clear()
            tables.clear()
        elif kind in (2, 33, 34):
            if pending:
                raise ValueError('incomplete transaction')
            tables.clear()
        elif kind in (24, 39, 40):
            raise ValueError('unsupported row event')
        pos = end
    if pending:
        raise ValueError('missing commit')
    return committed


def _orders(t):
    idx = MYSQL + '/binlog.index'
    raw = read_all(t, idx, 16384)
    names = [line.removeprefix(b'./').removeprefix(b'/var/lib/mysql/') for line in raw.splitlines()]
    if not 0 < len(names) <= 32 or any(not re.fullmatch(rb'binlog\.\d{6}', n) for n in names):
        raise ValueError('index')
    if any(int(b[-6:]) != int(a[-6:])+1 for a,b in zip(names, names[1:])):
        raise ValueError('log gap')
    orders, paths = {}, []
    total = 0
    for name in names:
        path = MYSQL + '/' + name.decode()
        data = read_all(t, path, min(4*MIB, 12*MIB-total))
        total += len(data)
        for key, wh, pos in parse_log(data, t.check):
            orders.setdefault(key, wh)
            loc = path + ' · UPDATE_ROWS @' + str(pos)
            if loc not in paths:
                paths.append(loc)
    if not orders:
        raise ValueError('no qualifying transition')
    groups = '、'.join(f'{k} → SELF {v} 单' for k,v in sorted(Counter(orders.values()).items())[:10])
    return (str(len(orders)), ' ↔ '.join(paths[:4]),
            f'依索引检查 {len(names)} 个 binlog 的 CRC32、表映射、完整行前后值和 XID 提交。'
            f'以 shipped_at 的日期筛选，按 id 去重，排除新增行及仅改数量的订单。{groups}。')


def _nginx(t):
    config = read_all(t, NGINX, 65536)
    if not config:
        return
    names = re.findall(rb'(?m)^\s*server_name\s+([A-Za-z0-9.-]+)\s*;', config)
    if len(names) != 1 or not re.search(rb'(?m)^\s*root\s+/var/www/wh-promo\s*;', config):
        return
    base = read_all(t, '/etc/nginx/nginx.conf', 512*1024)
    linked = (re.search(rb'(?m)^\s*include\s+/etc/nginx/sites-enabled/\*\s*;', base)
              and t.link_target(ENABLED) == NGINX)
    port = re.search(rb'(?m)^\s*listen\s+(\d+)\s*;', config)
    method = ('nginx.conf 包含 sites-enabled，启用链接指向此配置，已排除旧站点。' if linked
              else '只发现可用站点配置，未确认启用链接。')
    if port:
        method += '配置监听 ' + port[1].decode() + '。'
    return names[0].decode(), NGINX + (' ↔ ' + ENABLED if linked else ''), method, '已核实' if linked else '待复核'


def login_counts(data):
    matches = LOGIN.findall(data)
    return (sum(day == b'14' for day, hr in matches),
            sum((day == b'13' and int(hr) >= 16) or (day == b'14' and int(hr) < 16) for day, hr in matches))


def enrich_operations(t, report):
    deep = report.get('mode') == 'deep'
    def present(p):
        return t.allowed(p) and t.exists(p)
    def add(n, q, a, path, method, status='已核实'):
        report['questions'].append(dict(q=f'第 {n} 题 · {q}', a=a, path=path, method=method, status=status))
    promo = present(NGINX)
    orders = present(MYSQL+'/wms/outbound_order.ibd')
    if promo:
        result = _nginx(t)
        if result:
            add(66, 'Nginx 宣传站点的 server_name 是什么？', *result)
    if deep and orders:
        try:
            details = _orders(t)
        except (ValueError, OSError):
            details = ('未确认', MYSQL+'/binlog.index', '日志不全、格式不匹配或未见已提交的目标变更。无法由当前 SELF 行数倒推出修改量。', '待复核')
        add(67, '发货日期为 2026-11-14 且仓库被统一改成 SELF 的出库单有多少？', *details)
    if deep and (promo or orders or t.scope in ('/var/log', AUTH)) and present(AUTH):
        raw = read_all(t, AUTH, 8*MIB)
        zone = read_all(t, '/etc/timezone', 256).strip()
        syslog = read_all(t, '/var/log/syslog', 4*MIB)
        dated = re.search(rb'(?m)^Nov 14 .{1,170}RTC time: [\d:]+, date: 2026-11-14\b', syslog)
        rotated = (t.allowed('/var/log') and any(p.startswith(AUTH+'.') for p in t.files('/var/log')))
        local, bj = login_counts(raw)
        method = '仅计 sshd 的 Accepted password 事件，排除公钥、失败和会话开启记录。'
        path = AUTH
        if zone in (b'UTC', b'Etc/UTC'):
            method += f'系统使用 UTC。若改按北京时间统计，同份日志为 {bj} 次。'
            path += ' ↔ /etc/timezone'
        if dated:
            method += '传统日志省略年份，已用同日内核 RTC 记录核对年份。'
            path += ' ↔ /var/log/syslog'
        else:
            method += '未能确认传统日志的年份。'
        if rotated:
            method += '未合并轮转日志。'
        confirmed = bool(raw and dated and zone in (b'UTC', b'Etc/UTC') and not rotated and local)
        add(68, '2026-11-14 按服务器日志日期统计，SSH 密码登录成功多少次？',
            str(local) if raw and local else '未确认', path, method, '已核实' if confirmed else '待复核')
