"""Correlate the deployed file with the workbench on this server only."""
from __future__ import annotations

from datetime import datetime, timezone, timedelta
import hashlib
import posixpath as pp
import re
import sqlite3
import time

from visibility import visible_value


MIB = 1024**2
WEB = '/var/www/wh-promo/promo.mp4'
ENGINES = ('/opt/vsynth/engine', '/engine')
DIGEST = re.compile(r'[a-fA-F0-9]{64}')
EXPORT = re.compile(r'export_[0-9]{1,16}\.mp4')
BEIJING = timezone(timedelta(hours=8))
LABELS = {
    59: '站点 promo.mp4 与工作台的哪份导出文件相同？',
    60: '站点成片对应的工作台提交账号是什么？',
    61: '工作台服务使用什么协议、路由和端口？',
    62: '站点成片首次完整下载的北京时间是什么？',
}


def _size(tree, path):
    if hasattr(tree, 'allowed') and not tree.allowed(path):
        return 0
    try:
        return tree.size(path) if tree.exists(path) else 0
    except (OSError, KeyError, ValueError):
        return 0


def _read(tree, path, cap):
    n = _size(tree, path)
    if not 0 < n <= min(cap, getattr(tree, 'maxfile', cap)):
        return b''
    if getattr(tree, 'bytes', 0) + n > getattr(tree, 'limit', 2**63):
        return b''
    try:
        data = tree.read(path, n)
        return data if len(data) == n else b''
    except (OSError, KeyError, ValueError):
        return b''


def _hash(tree, path):
    data = _read(tree, path, 32 * MIB)
    return hashlib.sha256(data).hexdigest() if data else ''


def _instant(value):
    if not isinstance(value, str) or len(value) > 48:
        return None
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return dt.astimezone(BEIJING) if dt.utcoffset() is not None else None
    except (ValueError, OverflowError):
        return None


def _endpoint(source):
    # Only literal route prefixes and numeric ports, never HTTP log paths.
    routes, ports = {}, {}
    for line_no, line in enumerate(source.decode('utf-8', 'replace').splitlines(), 1):
        if line.lstrip().startswith('#'):
            continue
        route = re.search(r"""['"]url_path['"]\s*:\s*['"](/[A-Za-z_-]{1,16}/)['"]\s*\+""", line)
        if route:
            routes[route[1]] = line_no
        listener = re.search(
            r"""\b(?:ThreadingHTTPServer|HTTPServer)\s*\(\s*\(\s*['"][^'"]{0,128}['"]\s*,\s*(\d{1,5})\s*\)""",
            line)
        if listener and 0 < int(listener[1]) <= 65535:
            ports[int(listener[1])] = line_no
    if len(routes) != 1 or len(ports) != 1 or b'wrap_socket' in source:
        return '未确认', '当前范围内没有可唯一核实的分享路由和 HTTP 监听声明。'
    route, line1 = next(iter(routes.items()))
    port, line2 = next(iter(ports.items()))
    return (f'HTTP · {route}{{分享标识}} · {port}',
            f'第 {line1} 行拼接分享路径，第 {line2} 行声明 HTTP 监听端口。仅列静态配置，未访问链接。')


def _tables(connection):
    found = {name for name, in connection.execute(
        "SELECT name FROM pragma_table_list WHERE schema='main' AND type='table' "
        "AND name IN ('users','runs','shares','downloads','audit')")}
    required = {
        'users': {'login'},
        'runs': {'run_id','submitter','status','output_path','sha256','bytes','started_at'},
        'shares': {'run_id','share_id'},
        'downloads': {'share_id','at','method','status','completed','bytes_sent','sha256'},
        'audit': {'kind','actor','at'},
    }
    return {name for name in found if required[name].issubset(
        c for c, in connection.execute("SELECT name FROM pragma_table_xinfo(?, 'main') WHERE hidden=0", (name,)))}


def _runs(connection):
    # Restrict even the output filename to workbench-generated media names.
    rows = connection.execute(
        "SELECT output_path, sha256, bytes FROM runs WHERE status='completed' LIMIT 501").fetchall()
    if len(rows) > 500:
        return []
    candidates = []
    for path, digest, size in rows:
        if not isinstance(path, str) or not isinstance(digest, str) or not DIGEST.fullmatch(digest):
            continue
        filename = pp.basename(path)
        if (EXPORT.fullmatch(filename) and type(size) is int and size > 0
                and pp.dirname(path) in ('/opt/vsynth/engine/output/stock', '/engine/output/stock',
                                         'output/stock', 'stock', '')):
            candidates.append((path, digest, size))
    return candidates


def _account(connection, candidate):
    names = connection.execute("""
        SELECT DISTINCT u.login
        FROM runs r JOIN users u ON u.login=r.submitter
        JOIN audit a ON a.actor=u.login AND a.kind='login'
        WHERE r.output_path=? AND r.sha256=? AND r.bytes=? AND r.status='completed'
          AND julianday(a.at)<=julianday(r.started_at)
        LIMIT 2
    """, candidate).fetchall()
    if len(names) == 1:
        account = names[0][0]
        if (isinstance(account, str) and re.fullmatch(r'[\w.-]{1,48}', account)
                and visible_value('username', account) == account):
            return account
    return ''


def _downloads(connection, candidate):
    records = connection.execute("""
        SELECT d.at, d.method, d.status, d.completed, d.bytes_sent
        FROM runs r JOIN shares s ON s.run_id=r.run_id
                    JOIN downloads d ON d.share_id=s.share_id
        WHERE r.output_path=? AND r.sha256=? AND r.bytes=? AND r.status='completed'
          AND d.sha256=r.sha256
        LIMIT 10001
    """, candidate).fetchall()
    if len(records) > 10000:
        return '', '关联记录超过核对范围，无法确认最早时间。'
    get = [_instant(at) for at, method, status, done, n in records
           if method == 'GET' and status == 200 and done == 1 and n == candidate[2]]
    heads = sum(row[1] == 'HEAD' for row in records)
    method = (f'按运行和分享关联，复核成片 SHA-256。仅计 HTTP 200、完成标记为 1 且字节数与成片一致的 GET，'
              f'共 {len(get)} 次，排除 {heads} 次 HEAD 和其他成片。取最早 at 换算 UTC+8，舍去小数秒。')
    if not get or any(t is None for t in get):
        return '', method + '未见完整下载，或时间缺少有效时区。'
    return min(get).strftime('%Y-%m-%d %H:%M:%S'), method


def _match(tree, engine, runs):
    """Return matched run, confidence text, proof and source paths."""
    filename = WEB
    name = '站点 promo.mp4'
    target = _hash(tree, WEB)
    if not target:
        visible_size = _size(tree, WEB)
        candidates = [pp.basename(p) for p, h, size in runs if size == visible_size]
        proof = f'当前可见 {len(runs)} 次导出，缺少可读取的站点成片摘要。'
        if len(candidates) == 1:
            proof += '仅按字节数匹配到 ' + candidates[0] + '，不足以认定。请在服务器根目录深入分析。'
        return None, '', proof, filename if visible_size else ''
    matches = [row for row in runs if row[1].lower() == target]
    if len(matches) != 1:
        return None, '', f'{name}的完整摘要匹配到 {len(matches)} 次导出，无法唯一对应。', filename
    selected = matches[0]
    output = pp.join(engine, 'output/stock', pp.basename(selected[0]))
    actual = _hash(tree, output)
    paths = ' ↔ '.join(x for x in (filename, output) if x)
    if actual and (actual != target or _size(tree, output) != selected[2]):
        return None, '', '导出文件与运行记录不一致，无法确认。', paths
    proof = f'{name} 与成功运行记录的 SHA-256 一致，摘要为 {target}。'
    proof += '另已复核导出文件完整摘要及字节数。' if actual else '当前范围内未能独立校验导出文件。'
    label = '' if actual else '待复核候选 · '
    return selected, label, proof, paths


def enrich_video(tree, report):
    """Append safe question dictionaries where the current SFTP scope permits."""
    engine = next((root for root in ENGINES
                   if any(_size(tree, root + '/stock_worker/' + name)
                          for name in ('workbench.db', 'server.py'))), None)
    if not engine:
        return report
    db = engine + '/stock_worker/workbench.db'
    server = engine + '/stock_worker/server.py'
    questions = report.setdefault('questions', [])
    pending = {}
    # Quick analysis reads only the small service declaration, never the video or the DB.
    data = b'' if report.get('mode') == 'quick' else _read(tree, db, 8 * MIB)
    source = _read(tree, server, 256 * 1024)
    if not data and not source:
        return report
    answer, method = _endpoint(source)
    pending[61] = answer, method, server
    issue = '当前范围内没有可核对的工作台运行记录。'
    if data[:16] == b'SQLite format 3\0':
        connection = sqlite3.connect(':memory:')
        try:
            if data[18:20] == b'\x02\x02':
                data = data[:18] + b'\x01\x01' + data[20:]
            connection.deserialize(data)
            connection.execute('PRAGMA trusted_schema=OFF')
            connection.execute('PRAGMA query_only=ON')
            connection.execute('PRAGMA temp_store=MEMORY')
            connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 2 * MIB)
            connection.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
            deadline = time.monotonic() + 3
            connection.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
            tables = _tables(connection)
            if 'runs' in tables:
                selected, prefix, issue, paths = _match(tree, engine, _runs(connection))
                pending[59] = (prefix + pp.basename(selected[0]) if selected else '未确认',
                               issue, ' ↔ '.join(x for x in (paths, db + ' · runs') if x))
                if selected:
                    # The media may take several seconds over SFTP. Bound the
                    # SQLite queries independently of that network transfer.
                    deadline = time.monotonic() + 3
                    connection.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
                    if {'users', 'audit'} <= tables:
                        account = _account(connection, selected)
                        basis = '用 runs.submitter 核对 users.login，并确认提交前存在同账号的登录事件。'
                        if prefix:
                            basis += '仅对应当前候选成片。'
                        pending[60] = (prefix + account if account else '未确认', basis, db + ' · runs / users / audit')
                    if {'shares', 'downloads'} <= tables:
                        stamp, basis = _downloads(connection, selected)
                        if prefix:
                            basis += '仅对应当前候选成片。'
                        pending[62] = (prefix + stamp if stamp else '未确认', basis, db + ' · runs / shares / downloads')
                    issue = '当前工作台缺少核对所需的数据表。'
        except (sqlite3.Error, ValueError, UnicodeError):
            issue = '工作台主文件或表结构无法可靠解析。未合并 WAL。'
        finally:
            connection.close()
    for number, title in LABELS.items():
        answer, method, path = pending.get(number, ('未确认', issue, db))
        if not any(row.get('q') == title and row.get('path') == path for row in questions):
            questions.append(dict(q=title, a=answer, path=path, method=method))
    return report

