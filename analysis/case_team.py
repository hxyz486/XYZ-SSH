"""Read-only evidence for the 2025 team exercise. No Git, Java, service or DB commands."""
from __future__ import annotations

import gzip
import io
import ipaddress
import json
import posixpath as pp
import re
import stat
import struct
import zipfile
import zlib
from collections import Counter
from datetime import datetime, timedelta, timezone

from records import pg_records
from visibility import HIDDEN, visible_value

MIB = 1024 ** 2
CHINA = timezone(timedelta(hours=8))
UNITS = '/etc/systemd/system'
RAILS = '/var/log/gitlab/gitlab-rails'
GIT = '/opt/gitlab-ce/git-data/repositories/@hashed'
HTTP = '/var/opt/gitlab/nginx/conf/gitlab-http.conf'
PG = '/var/opt/gitlab/postgresql/data'
ADMIN = '/home/CCY/oim-server-manage'
JAR = ADMIN + '/oim-server-manage-server.jar'
ES = '/root/elasticsearch-data/nodes/0/indices'
GROUP_INDEX = b'ccy_group_message_index'
USER = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,62}')
EMAIL = re.compile(r'[\w.+-]{1,64}@(?:[A-Za-z0-9-]{1,63}\.)+[A-Za-z]{2,30}')
OID = re.compile(r'[a-f0-9]{40}')
MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()


def _guard(test):
    if not test:
        raise ValueError('metadata incomplete')


def _allowed(t, path):
    return getattr(t, 'allowed', lambda p: True)(path)


def _has(t, path):
    return _allowed(t, path) and t.exists(path)


def _space(t, size):
    return size + getattr(t, 'bytes', 0) <= getattr(t, 'limit', 1 << 40)


def _read(t, path, cap):
    _guard(_has(t, path))
    size = t.size(path)
    _guard(0 <= size <= cap and _space(t, size + 131072))
    if size > getattr(t, 'maxfile', 1 << 40):
        # The quick pass has a per-file limit. A partial log is never a total.
        raise ValueError('oversized file')
    data = t.read(path, size)
    _guard(len(data) == size)
    return data


def _archive(t, path):
    _guard(_has(t, path))
    return getattr(t, 'archive', t.open)(path)


def _safe(field, value, pattern):
    if isinstance(value, str) and pattern.fullmatch(value):
        result = visible_value(field, value)
        if result and result != HIDDEN and result == value:
            return result
    return ''


def _unit_links(t, add):
    if not _has(t, UNITS):
        return
    links = set()
    for folder in list(t.dirs(UNITS))[:60]:
        if not re.fullmatch(r'[\w@.-]+\.(?:wants|requires)', pp.basename(folder)):
            continue
        if hasattr(t, 'unit_links'):
            t.list(folder)
            names = t.unit_links.get(folder, ())
        elif getattr(t, 'fs', None) is not None:
            # Evidence adapters hide symlinks by default. Read only entry names and types.
            names = (e.filename for e in t.node(folder).iterdir() if e.filetype == stat.S_IFLNK)
        else:
            continue
        links.update(x for x in names if re.fullmatch(r'[\w@.\\:-]+\.service', x))
    if links:
        add(36, '开机启用的 systemd 服务有多少个？', len(links), UNITS,
            '按 .wants 和 .requires 目录中 .service 符号链接名去重。未跟随链接，'
            '模板实例、别名、失效链接和生成单元可能影响 enabled 口径。', '待核实')


def _kernel(t, add):
    for p in ('/var/log/dmesg', '/var/log/dmesg.old', '/var/log/messages'):
        if not _has(t, p) or t.size(p) > MIB:
            continue
        matches = re.findall(
            rb'Linux version [^\r\n]{1,384}?\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) '
            rb'([A-Z][a-z]{2}) +(\d{1,2}) (\d\d):(\d\d):(\d\d) (?:UTC|GMT) (\d{4})\b',
            _read(t, p, MIB))
        if matches:
            month, day, hour, minute, sec, year = matches[-1]
            stamp = datetime(int(year), MONTHS.index(month.decode()) + 1, int(day),
                             int(hour), int(minute), int(sec), tzinfo=timezone.utc)
            add(37, '内核编译的北京时间是什么？', stamp.astimezone(CHINA).strftime('%Y-%m-%d %H:%M:%S'),
                p, '取最近一次 Linux version 行内的 UTC 编译时间，换算为 UTC+8。')
            return


def _port(t, add):
    ports = {int(p) for p in re.findall(
        rb'(?m)^[ \t]*listen[ \t]+(?:\*:|[\d.]+:|\[[0-9A-Fa-f:]+\]:)?(\d{1,5})(?=[ \t;])',
        _read(t, HTTP, 256 * 1024)) if 0 < int(p) <= 65535}
    if len(ports) == 1:
        add(38, 'GitLab 对外配置的 HTTP 服务端口是多少？', ports.pop(), HTTP,
            '读取 GitLab 自带 Nginx 虚拟主机的有效 listen 指令。')


def _logs(t, base):
    # Include every numbered rotation, require contiguous files and complete JSON rows.
    found = {}
    for p in t.files(RAILS):
        name = pp.basename(p)
        if not name.startswith(base):
            continue
        m = re.fullmatch(re.escape(base) + r'(?:\.(\d{1,3})(?:\.gz)?)?', name)
        _guard(m and int(m[1] or 0) not in found)
        found[int(m[1] or 0)] = p
    _guard(found and len(found) <= 16 and sorted(found) == list(range(len(found))))
    remaining = 24 * MIB
    for i in reversed(range(len(found))):
        p = found[i]
        raw = _read(t, p, 5 * MIB)
        if p.endswith('.gz'):
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
                raw = stream.read(remaining + 1)
        remaining -= len(raw)
        _guard(remaining >= 0)
        for offset, line in enumerate(io.BytesIO(raw)):
            if offset == 0 and line.startswith(b'# Logfile created on ') and len(line) < 160:
                continue
            if line.strip():
                _guard(len(line) <= 512 * 1024)
                row = json.loads(line)
                _guard(isinstance(row, dict))
                yield row


def _failures(t, add):
    count = 0
    ids = set()
    rows = 0
    for row in _logs(t, 'application_json.log'):
        rows += 1
        if (row.get('meta.caller_id') == 'SessionsController#create'
                and str(row.get('message', '')).startswith('Failed Login:')):
            key = row.get('correlation_id')
            if key and key in ids:
                continue
            if key:
                ids.add(key)
            count += 1
    if rows:
        add(39, 'GitLab 日志记录了多少次登录失败？', count, RAILS + '/application_json.log*',
            '核对当前及全部连续编号轮转日志，匹配创建登录请求的 Failed Login 事件，'
            '按非空请求关联标识去重。')


def _activity(t, add):
    users = set()
    count = 0
    profiles = {}
    for row in _logs(t, 'production_json.log'):
        controller, action = row.get('controller'), row.get('action')
        user = _safe('username', row.get('username'), USER)
        if row.get('meta.user', user) != user:
            user = ''
        if (controller == 'Projects::RepositoriesController' and action == 'archive'
                and row.get('method') == 'GET' and row.get('status') == 200):
            users.add(user)
            count += 1
        if (controller != 'UserSettings::ProfilesController' or action != 'update'
                or row.get('status') not in (302, 303) or user != 'root'):
            continue
        stamp = datetime.fromisoformat(row['time'].replace('Z', '+00:00'))
        _guard(stamp.tzinfo)
        # Only the e-mail on the account's own successful profile update is relevant.
        for item in row.get('params', ()):
            if isinstance(item, dict) and item.get('key') == 'user' and isinstance(item.get('value'), dict):
                value = _safe('email', item['value'].get('email'), EMAIL)
                profiles.setdefault(stamp, set()).add(value)
    if count and len(users) == 1 and '' not in users:
        add(43, '哪个用户名成功下载了 GitLab 仓库归档？', users.pop(), RAILS + '/production_json.log*',
            f'当前及轮转日志共有 {count} 次 GET archive 返回 200，用户名唯一。'
            '排除常规 Git 拉取。日志只能证明下载，不能单独证明传播。')
    if profiles:
        values = profiles[max(profiles)]
        if len(values) == 1 and '' not in values:
            return values.pop()
    return ''


def _pg_headers(data):
    """Yield tuple bounds and null flags without decoding unrequested columns."""
    _guard(len(data) % 8192 == 0)
    for start in range(0, len(data), 8192):
        page = memoryview(data)[start:start + 8192]
        if not any(page[:24]):
            continue
        low, high, end, version = struct.unpack_from('<HHHH', page, 12)
        _guard(24 <= low <= high <= end <= 8192 and version == 8196)
        for i in range(24, low, 4):
            lp = struct.unpack_from('<I', page, i)[0]
            if lp >> 15 & 3 != 1:
                continue
            pos, size = lp & 32767, lp >> 17
            _guard(high <= pos and 23 <= size and pos + size <= end)
            xmax = struct.unpack_from('<I', page, pos + 4)[0]
            ncols, flags, offset = struct.unpack_from('<HHB', page, pos + 18)
            if flags & 0x300 == 0x200 or (xmax and not flags & 0x0880):
                continue
            _guard(23 <= offset <= size and ncols & 0x7ff >= 19)
            yield page[pos:pos + size], offset, flags


def _project_email(data, attrs):
    """GitLab 17.7 users layout. Only deserialize username and root's email."""
    _guard(set(attrs) == set(range(1, 20)) and attrs[2][2] == b'email' and attrs[19][2] == b'username')
    _guard(attrs[1][:2] == (8, 8) and attrs[2][0] == attrs[19][0] == -1)
    hits = set()
    for buf, cur, mask in _pg_headers(data):
        email = None
        for i in range(1, 20):
            if mask & 1 and not buf[23 + (i - 1)//8] & (1 << ((i - 1) % 8)):
                continue
            length, align, _ = attrs[i]
            _guard(length in (1, 2, 4, 8, -1) and cur < len(buf))
            if length > 0 or buf[cur] == 0:
                cur = (cur + align - 1) // align * align
            if length == -1:
                short = buf[cur] & 1
                _guard(buf[cur] != 1 and (short or not buf[cur] & 3))
                length = buf[cur] >> 1 if short else struct.unpack_from('<I', buf, cur)[0] >> 2
                skip = 1 if short else 4
                _guard(skip <= length <= len(buf) - cur)
                if i == 2:
                    email = (cur + skip, cur + length)
                if i == 19 and email and buf[cur + skip:cur + length] == b'root':
                    value = bytes(buf[email[0]:email[1]]).decode('utf-8')
                    hits.add(_safe('email', value, EMAIL))
            cur += length
            _guard(cur <= len(buf))
    return hits.pop() if len(hits) == 1 else ''


def _pg(t):
    """Resolve through pg_class/pg_attribute, never assume a filenode number."""
    if not _has(t, PG + '/PG_VERSION') or _read(t, PG + '/PG_VERSION', 32).strip() != b'14':
        return None
    for folder in list(t.dirs(PG + '/base'))[:12]:
        if not re.fullmatch(r'[0-9]{1,10}', pp.basename(folder)) or int(pp.basename(folder)) < 16384:
            continue
        rels = {}
        catalog = _read(t, folder + '/1259', 4 * MIB)
        for r in pg_records(io.BytesIO(catalog), len(catalog) // 8192):
            if len(r) < 118 or r[115] != 114 or struct.unpack_from('<I', r, 68)[0] != 2200:
                continue
            name = r[4:68].partition(b'\0')[0]
            if name in (b'users', b'projects', b'namespaces', b'events', b'issues', b'merge_requests'):
                rels[name] = (struct.unpack_from('<I', r)[0], struct.unpack_from('<I', r, 88)[0])
        if len(rels) != 6:
            continue
        attrs = {}
        catalog = _read(t, folder + '/1249', 12 * MIB)
        for r in pg_records(io.BytesIO(catalog), len(catalog) // 8192):
            if len(r) < 94 or struct.unpack_from('<I', r)[0] != rels[b'users'][0]:
                continue
            size, i = struct.unpack_from('<hh', r, 76)
            if 1 <= i <= 19:
                align = {'i': 4, 'd': 8, 'c': 1, 's': 2}[chr(r[93])]
                attrs[i] = size, align, r[4:68].partition(b'\0')[0] if i in (2, 19) else None
        path = folder + '/' + str(rels[b'users'][1])
        _guard(not _has(t, path + '.1'))
        raw = _read(t, path, MIB)
        value = _project_email(raw, attrs)
        counts = []
        for name, label in ((b'projects', '项目'), (b'namespaces', '命名空间'), (b'events', '事件')):
            source = folder + '/' + str(rels[name][1])
            if _has(t, source) and not _has(t, source + '.1') and t.size(source) <= MIB:
                data = _read(t, source, MIB)
                count = sum(1 for _ in pg_records(io.BytesIO(data), len(data)//8192))
                counts.append(f'{label} {count}')
        return value, path, '、'.join(counts)
    return None


def _git_index(t, root):
    entries = {}
    pack = root + '/objects/pack'
    for f in t.files(pack):
        if not re.fullmatch(r'pack-[0-9a-f]{40}\.idx', pp.basename(f)):
            continue
        index = _read(t, f, 256 * 1024)
        _guard(index[:8] == b'\xfftOc\x00\x00\x00\x02')
        n = int.from_bytes(index[1028:1032], 'big')
        _guard(n < 4096 and len(index) >= 1072 + 28*n)
        name = f[:-4] + '.pack'
        for i in range(n):
            offset = struct.unpack_from('>I', index, 1032 + 24*n + 4*i)[0]
            _guard(12 <= offset < 0x80000000)
            entries[index[1032+20*i:1052+20*i].hex()] = name, offset
        _guard(len(entries) <= 4096)
    return entries


def _commit(t, root, oid, entries):
    _guard(OID.fullmatch(oid))
    z = zlib.decompressobj()
    if oid in entries:
        p, off = entries[oid]
        _guard(_space(t, 2 * 131072))
        with _archive(t, p) as stream:
            _guard(stream.read(8) in (b'PACK\0\0\0\2', b'PACK\0\0\0\3'))
            stream.seek(off)
            buf = stream.read(min(65536, t.size(p) - off))
        # Delta objects are not standalone commits. Never infer a root across a gap.
        _guard(buf and (buf[0] >> 4) & 7 == 1)
        length = buf[0] & 15
        i = 1
        while buf[i-1] & 128:
            _guard(i < 5)
            length |= (buf[i] & 127) << (4 + 7*(i-1))
            i += 1
        _guard(length <= 65536)
        raw = z.decompress(buf[i:], 65537)
        _guard(z.eof and len(raw) == length)
    else:
        raw = z.decompress(_read(t, root + '/objects/' + oid[:2] + '/' + oid[2:], 65536), 65537)
        head, _, raw = raw.partition(b'\0')
        _guard(z.eof and head == b'commit ' + str(len(raw)).encode())
    header = raw.partition(b'\n\n')[0].splitlines()
    _guard(re.fullmatch(rb'tree [a-f0-9]{40}', header[0]))
    parents = [line[7:].decode('ascii') for line in header if line.startswith(b'parent ')]
    stamps = [re.search(rb' (\d{9,10}) [+-]\d{4}$', line) for line in header if line.startswith(b'committer ')]
    _guard(len(stamps) == 1 and stamps[0] and all(OID.fullmatch(p) for p in parents))
    return parents, int(stamps[0][1])


def _first_commit(t, add):
    roots = [GIT]
    for pattern in (r'[0-9a-f]{2}', r'[0-9a-f]{2}', r'[a-f0-9]{64}\.git'):
        roots = [p for d in roots for p in t.dirs(d) if re.fullmatch(pattern, pp.basename(p))]
        _guard(0 < len(roots) <= 16)
    _guard(len(roots) == 1)
    root = roots[0]
    head = _read(t, root + '/HEAD', 256).decode('ascii').strip()
    if head.startswith('ref: '):
        _guard(re.fullmatch(r'ref: refs/heads/[a-zA-Z0-9_-][\w.-]{0,80}', head))
        head = _read(t, root + '/' + head[5:], 128).decode('ascii').strip()
    entries = _git_index(t, root)
    seen, pending, roots = set(), [head], []
    while pending:
        oid = pending.pop()
        if oid in seen:
            continue
        _guard(len(seen) < 32)
        seen.add(oid)
        parents, stamp = _commit(t, root, oid, entries)
        if not parents:
            roots.append(stamp)
        pending.extend(parents)
    if len(roots) == 1:
        date = datetime.fromtimestamp(roots[0], CHINA).strftime('%Y-%m-%d %H:%M:%S')
        add(41, 'GitLab 仓库第一次提交的北京时间是什么？', date, root + '/HEAD',
            f'从默认分支沿 parent 追溯 {len(seen)} 个提交，通过 Git 索引定位打包对象。'
            '按唯一无父提交的 committer 时间换算 UTC+8，排除 Wiki 仓库。')


def _origin(t, add):
    path = ADMIN + '/.git/config'
    values = []
    origin = False
    for line in _read(t, path, 32768).splitlines():
        if line.strip().startswith(b'['):
            origin = bool(re.fullmatch(rb'\[remote[ \t]+"origin"\]', line.strip(), re.I))
        elif origin and re.match(rb'^\s*url\s*=', line, re.I):
            match = re.fullmatch(
                rb'\s*url\s*=\s*https?://([0-9.]+)(?::[0-9]{1,5})?/[A-Za-z0-9_./-]+[ \t]*', line, re.I)
            _guard(match)
            address = ipaddress.IPv4Address(match[1].decode('ascii'))
            _guard(any(address in ipaddress.ip_network(net) for net in
                       ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))
            values.append(str(address))
    if len(values) == 1:
        add(44, '后台项目 Git 配置中 origin 的服务器 IP 是什么？', values[0], path,
            '只提取 origin 中格式明确的内网 IPv4。排除含用户信息、参数及片段的地址，不发起连接。')


def _admin_port(t, add):
    p = ADMIN + '/config/application.yml'
    source = _read(t, p, 262144)
    enabled = False
    ports = []
    for line in source.splitlines():
        if not line.strip() or line.lstrip().startswith(b'#'):
            continue
        if not line.startswith((b' ', b'\t')):
            enabled = bool(re.fullmatch(rb'server:\s*(?:#.*)?', line))
        if enabled:
            m = re.fullmatch(rb'  port:[ \t]*(\d{1,5})\s*(?:#.*)?', line)
            if m:
                ports.append(int(m[1]))
    _guard(len(ports) == 1 and 0 < ports[0] <= 65535)
    basis = '取管理服务外置 application.yml 中 server.port，排除其他组件的端口。'
    log = ADMIN + '/logs/oim-server-manager-server.log'
    if _has(t, log) and t.size(log) <= 512 * 1024:
        starts = re.findall(rb'(?i)started on port\(s\):\s*(\d{1,5})\s*\(http\)', _read(t, log, 512*1024))
        if starts and int(starts[-1]) == ports[0]:
            p += ' ↔ ' + log
            basis += '最新一次 HTTP 启动日志与配置一致。'
    add(45, '后台管理服务的端口是多少？', ports[0], p, basis)


def _entry(z, name, cap):
    info = z.getinfo(name)
    _guard(0 < info.file_size <= cap and info.compress_size <= cap and not info.flag_bits & 1)
    with z.open(info) as fp:
        b = fp.read(cap + 1)
    _guard(len(b) == info.file_size)
    return b


def _admin_jar(t, add):
    _guard(t.size(JAR) < 256*MIB and _space(t, MIB))
    package = 'com/im/server/general/'
    classes = 'BOOT-INF/classes/' + package + 'manage/system/'
    with _archive(t, JAR) as f, zipfile.ZipFile(f) as z:
        _guard(len(z.filelist) < 10000)
        versions = [m[1] for n in z.namelist() if (m := re.fullmatch(
            r'BOOT-INF/lib/spring-boot-(\d+\.\d+\.\d+(?:\.RELEASE)?)\.jar', n))]
        if len(versions) == 1:
            add(46, '后台管理服务的 Spring Boot 版本是什么？', versions[0].removesuffix('.RELEASE'),
                JAR + '!/BOOT-INF/lib/spring-boot-' + versions[0] + '.jar',
                '管理服务归档中的 Spring Boot 依赖版本为 ' + versions[0] + '。')
        controller = _entry(z, classes + 'controller/AdminController.class', 256*1024)
        service = _entry(z, classes + 'service/UserService.class', 256*1024)
        _guard(b'/admin/list' in controller and b'/manage/system/service/UserService' in controller
               and b'/common/dao/UserMapper' in service)
        dependencies = [n for n in z.namelist() if re.fullmatch(
            r'BOOT-INF/lib/oim-server-common-[\d.]+\.jar', n)]
        _guard(len(dependencies) == 1)
        dependency = _entry(z, dependencies[0], 2*MIB)
    with zipfile.ZipFile(io.BytesIO(dependency)) as lib:
        user = _entry(lib, package + 'common/bean/User.class', 256*1024)
        mapper = _entry(lib, package + 'common/dao/UserMapper.class', 256*1024)
        _guard(b'type_admin' in user)
        candidates = Counter(re.findall(rb'(?i)\bFROM\s+([A-Za-z_][A-Za-z_0-9]{0,63})\b', mapper))
        matches = [k for k in candidates if b'\x01' + len(k).to_bytes(2, 'big') + k in user]
        if len(matches) == 1 and candidates[matches[0]] > 1:
            add(47, '后台管理员存储在哪张业务表中？', matches[0].decode('ascii'),
                JAR + '!/' + dependencies[0] + '!/' + package + 'common/dao/UserMapper.class',
                '静态核对 AdminController → UserService → UserMapper 的引用、User 实体的管理员类型'
                '和映射语句共同指向的表名。未执行 Java 或 SQL。')


class _Lucene:
    """Read the bounded metadata subset emitted by the Lucene 8.6 writer."""
    def __init__(self, data, kind):
        _guard(data[:4] == b'\x3f\xd7\x6c\x17' and data[-16:-8] == b'\xc0\x28\x93\xe8\0\0\0\0')
        _guard(zlib.crc32(data[:-8]) == int.from_bytes(data[-8:], 'big'))
        self.f = io.BytesIO(data[4:-16])
        _guard(self.word() == kind)
        self.version = self.integer(4)
        if kind != b'state':
            self.ident = self.read(16)
            self.suffix = self.read(self.integer(1))

    def read(self, n):
        _guard(0 <= n <= 4096)
        b = self.f.read(n)
        _guard(len(b) == n)
        return b

    def integer(self, n):
        return int.from_bytes(self.read(n), 'big')

    def vint(self):
        result = 0
        for shift in range(0, 63, 7):
            x = self.integer(1)
            result |= (x & 127) << shift
            if x < 128:
                return result
        raise ValueError('bad variable integer')

    def word(self):
        return self.read(self.vint())

    def version_tuple(self):
        return (self.vint(), self.vint(), self.vint())


def _segments(data):
    """Return (name, id, deleted, soft-deleted) for the committed segments only."""
    r = _Lucene(data, b'segments')
    _guard(r.version == 10 and r.version_tuple()[:2] == (8, 6) and r.vint() == 8)
    r.read(8)
    r.vint()
    count = r.integer(4)
    _guard(count <= 300)
    if count:
        r.version_tuple()
    result = []
    names = set()
    for _ in range(count):
        name = r.word().decode('ascii')
        _guard(re.fullmatch(r'_[a-z0-9]{1,16}', name) and name not in names)
        names.add(name)
        ident = r.read(16)
        _guard(r.word() == b'Lucene86')
        r.read(8)
        deleted = r.integer(4)
        r.read(16)
        soft = r.integer(4)
        marker = r.integer(1)
        _guard(marker in (0, 1))
        if marker:
            r.read(16)
        # Updated field-info / doc-values file sets require a different parser.
        _guard(r.vint() == 0 and r.integer(4) == 0)
        result.append((name, ident, deleted, soft))
    return result


def _doc_count(data, ident):
    r = _Lucene(data, b'Lucene86SegmentInfo')
    _guard(r.version == 0 and r.ident == ident and not r.suffix)
    _guard(struct.unpack('>III', r.read(12))[:2] == (8, 6))
    has_min = r.integer(1)
    _guard(has_min in (0, 1))
    if has_min:
        r.read(12)
    count = r.integer(4)
    _guard(count < 0x80000000)
    return count


def _groups(t, add):
    roots = [p for p in t.dirs(ES) if re.fullmatch(r'[A-Za-z0-9_-]{22}', pp.basename(p))]
    _guard(0 < len(roots) <= 30)
    matches = []
    for d in roots:
        states = [(int(m[1]), p) for p in t.files(d + '/_state')
                  if (m := re.fullmatch(r'state-(\d{1,16})\.st', pp.basename(p)))]
        if not states:
            continue
        meta = _read(t, max(states)[1], 128 * 1024)
        _Lucene(meta, b'state')
        if re.search(b'index\\.provided_name.' + GROUP_INDEX + rb'(?![a-z_0-9])', meta):
            matches.append(d)
    _guard(len(matches) == 1)
    root = matches.pop()
    shards = sorted(p for p in t.dirs(root) if re.fullmatch(r'[0-9]{1,5}', pp.basename(p)))
    _guard(0 < len(shards) <= 30)
    total = deleted = segments = 0
    manifests = []
    for shard in shards:
        index = shard + '/index'
        generations = [(int(m[1], 36), p) for p in t.files(index)
                       if (m := re.fullmatch(r'segments_([a-z0-9]{1,14})', pp.basename(p)))]
        _guard(generations)
        latest = max(generations)[1]
        manifests.append(latest)
        entries = _segments(_read(t, latest, 128*1024))
        for name, ident, hard, soft in entries:
            count = _doc_count(_read(t, index + '/' + name + '.si', 128 * 1024), ident)
            _guard(count >= hard + soft)
            total += count
            deleted += hard + soft
            segments += 1
    add(50, 'Elasticsearch 群消息索引中有多少条已提交文档？', total - deleted,
        manifests[0], f'按 index.provided_name 确认 {GROUP_INDEX.decode()}，'
        f'核对 {len(shards)} 个本地分片最新提交和 {segments} 个活动段的 ID 及校验值。'
        f'共 {total} 条，扣除软硬删除 {deleted} 条。未重放事务日志，未读取聊天正文。')


def enrich_team(tree, report):
    """Append only evidence within the SSH session's selected scope. Never invoke commands."""
    t = tree
    questions = report.setdefault('questions', [])
    scope = getattr(t, 'scope', '/')

    def add(n, q, answer, path, method, status='已核实'):
        title = f'第 {n} 题 · {q}'
        if not any(x.get('q') == title for x in questions):
            item = dict(q=title, a=str(answer), path=path, method=method, status=status)
            if n in (42, 43, 44):
                item['sensitive'] = True
            questions.append(item)

    def run(fn, *args):
        try:
            return fn(t, *args)
        except Exception:
            # These parsers are independent. SFTP cancellation and budgets derive
            # from BaseException and are deliberately propagated to RemoteReader.
            return None

    gitlab = _has(t, GIT) or (scope != '/' and (
        _has(t, RAILS + '/application_json.log') or _has(t, PG + '/PG_VERSION')
        or _has(t, HTTP)))
    # Unit link counts and kernel timestamps apply to any Linux distribution.
    # A selected directory still limits each parser through _has / _allowed.
    run(_unit_links, add)
    run(_kernel, add)
    if gitlab:
        if _has(t, HTTP):
            run(_port, add)
        if _has(t, RAILS):
            run(_failures, add)
        if _has(t, GIT):
            run(_first_commit, add)
        profile = run(_activity, add) if _has(t, RAILS) else None
        pg = run(_pg) if report.get('mode') != 'quick' and _has(t, PG) else None
        log = RAILS + '/production_json.log*'
        if pg and pg[0]:
            email, path, counts = pg
            proof = '按 PostgreSQL 14 系统目录解析 users，限定 username 为 root，仅投影 email。'
            if counts:
                proof += '堆页可见记录估算为' + counts + '，未重放 WAL。'
            if profile == email:
                proof += '与最近成功提交的个人资料更新一致。'
                path += ' ↔ ' + log
            elif profile:
                proof += '与最近资料更新不一致，请核对在线数据库。'
            add(42, 'GitLab 中 root 的电子邮箱是什么？', email, path, proof,
                '待核实' if profile and profile != email else '已核实')
        elif profile:
            add(42, 'GitLab 中 root 的电子邮箱是什么？', profile, log,
                '来自 root 本人最近一次成功跳转的资料更新请求，仅取 user.email。'
                '需与当前用户表复核。', '待核实')
    if _has(t, JAR):
        run(_origin, add)
        run(_admin_port, add)
        run(_admin_jar, add)
    if _has(t, ES):
        run(_groups, add)
    return report
