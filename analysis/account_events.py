"""Read-only review of explicitly recorded sign-in outcomes in bounded samples."""
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import re

from case_operations import MIB, read_all
from samples import PAGE_SIZE, page_file
from server_info import AUDIT, CHINA
from visibility import HIDDEN, protected_table, visible_value


GITLAB_AUDIT = '/var/log/gitlab/gitlab-rails/audit_json.log'
TABLE = re.compile(r'(?:[a-z0-9_]{1,32}_)?(?:audit_(?:events?|logs?)|security_events?|'
                   r'sign_?in_(?:events?|logs?)|user_activity(?:_logs?)?)', re.I)
ACCOUNT = ('user_id', 'userid', 'account_id', 'actor_id', 'author_id', 'username',
           'user_name', 'account_name', 'actor_name', 'meta.user')
WHEN = ('event_time', 'occurred_at', 'login_time', 'timestamp', 'created_at', 'time', 'at')
ACTION = ('event_type', 'event_name', 'action', 'operation', 'event', 'kind')
OUTCOME = ('outcome', 'result', 'status')
FLAGS = ('success', 'is_success', 'succeeded')
ALLOWED = frozenset(ACCOUNT + WHEN + ACTION + OUTCOME + FLAGS)
LOGIN = r'(?:user_)?(?:login|sign_?in)'
WINDOW = timedelta(minutes=5)
MIN_FAILURES = 3
MAX_FINDINGS = 12


def _word(raw):
    return re.sub(r'[ .-]', '_', raw.strip().lower()) if isinstance(raw, str) and len(raw) <= 64 else ''


def _result(row):
    # A generic status code, HTTP code, or account status is never a login result.
    results = set()
    for key in ACTION:
        if key not in row:
            continue
        word = _word(row[key])
        if word == '登录' or re.fullmatch(LOGIN, word):
            continue
        if word == '登录失败' or re.fullmatch(rf'(?:failed_{LOGIN}|{LOGIN}_(?:failed|failure))', word):
            results.add(False)
        elif word == '登录成功' or re.fullmatch(rf'(?:successful_{LOGIN}|{LOGIN}_(?:success|succeeded))', word):
            results.add(True)
        else:
            return None
    if not any(key in row for key in ACTION):
        return None
    for key in OUTCOME:
        word = _word(row.get(key))
        if word in ('failure', 'failed', 'fail', '失败'):
            results.add(False)
        elif word in ('success', 'succeeded', 'successful', '成功'):
            results.add(True)
    for key in FLAGS:
        if key in row:
            value = str(row[key]).lower()
            if value in ('0', '1', 'true', 'false'):
                results.add(value in ('1', 'true'))
    return results.pop() if len(results) == 1 else None


def _stamp(value):
    text = str(value)
    if re.fullmatch(r'[12]\d{9}(?:\d{3})?', text):
        t = datetime.fromtimestamp(int(text[:10]), timezone.utc)
        return t.replace(microsecond=int(text[10:] or 0)*1000).astimezone(CHINA)
    if re.fullmatch(r'\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z| UTC|[+-]\d\d:?\d\d)?', text):
        t = datetime.fromisoformat(text.replace(' UTC', '+00:00'))
        return t.astimezone(CHINA) if t.tzinfo else t


def _event(row):
    if not isinstance(row, dict):
        return None
    # Do not parse free text or nested details, including request parameters.
    values = {}
    for key in row:
        if not isinstance(key, str) or key.lower() not in ALLOWED:
            continue
        raw = row[key]
        if raw is None:
            continue
        if key.lower() in values or type(raw) not in (str, int, bool) or len(str(raw)) > 96:
            return None
        values[key.lower()] = raw
    success = _result(values)
    key = next((k for k in ACCOUNT if k in values), None)
    if key is None or success is None:
        return None
    person = str(values[key])
    if (not re.fullmatch(r'\w[\w.@+-]{0,79}', person)
            or person.lower() in ('0', 'anonymous', 'unknown', 'null', 'none', 'true', 'false', HIDDEN)
            or visible_value(key, person) != person):
        return None
    try:
        stamp = _stamp(next((values[k] for k in WHEN if k in values), None))
    except (OSError, ValueError, OverflowError):
        return None
    if stamp:
        return (key, person, stamp.tzinfo), stamp, success


def _strongest(events):
    """Keep one review window per identity. Same-time conflicts break the sequence."""
    failures = deque()
    best = None
    for stamp, outcomes in sorted(events.items()):
        while failures and stamp - failures[0] > WINDOW:
            failures.popleft()
        if outcomes == {False}:
            failures.append(stamp)
        if len(outcomes) == 1 and len(failures) >= MIN_FAILURES:
            best = max(best or (), (True in outcomes, len(failures), stamp, failures[0]))
        if True in outcomes:
            failures.clear()
    return best


def _review(report, rows, source, path):
    groups = defaultdict(lambda: defaultdict(set))
    for row in rows:
        event = _event(row)
        if event:
            identity, stamp, success = event
            groups[identity][stamp].add(success)
    for (field, person, zone), events in groups.items():
        best = _strongest(events)
        if not best:
            continue
        success, count, end, start = best
        title = '多次登录失败后成功' if success else '短时多次登录失败'
        times = ' 至 '.join(t.replace(tzinfo=None).isoformat(' ') for t in (start, end))
        value = f'{field} {person} · {count} 次失败 · {times} ' + ('UTC+8' if zone else '原记录时区未知')
        basis = (f'{source}，样本 {len(rows)} 条。同一标识在 5 分钟内至少 3 次登录失败'
                 + ('，随后在同一窗口内登录成功' if success else '')
                 + '。同一时刻的相同结果合并计数。仅提示复核，不能确定操作人或认定入侵。')
        finding = dict(group=AUDIT, category='accountAudit', title=title, value=value,
                       basis=basis, path=path, status='待复核', sensitive=True)
        facts = report.setdefault('basicInfo', [])
        if len(facts) >= 280 or sum(x.get('category') == 'accountAudit' for x in facts) >= MAX_FINDINGS:
            return
        if finding not in facts:
            facts.append(finding)


class _Snapshot:
    """Check the original digest before projecting any rows, even on a live SFTP tree."""
    def __init__(self, tree, path, digest, cap):
        self.check = tree.check
        self.stop = tree.stop
        self.path = path
        # SftpTree.read updates the digest. Preserve the original catalog binding.
        try:
            self.data = read_all(tree, path, cap)
        finally:
            tree.file_hashes[path] = digest
        if not self.data or hashlib.sha256(self.data).hexdigest() != digest:
            raise ValueError('unavailable or changed sample')
        self.sourceSha256 = digest

    def size(self, path):
        if path != self.path:
            raise ValueError('unbound file')
        return len(self.data)

    def open(self, path):
        self.size(path)
        return io.BytesIO(self.data)


def _database_samples(tree, report, ceiling):
    attempts = 0
    for db in report.get('databases', ()):
        path = db.get('path', '')
        if not path.startswith('/') or not tree.allowed(path):
            continue
        snapshot = None
        for index, table in enumerate(db.get('tables', ())):
            name = table.get('name', '')
            if not TABLE.fullmatch(name) or protected_table(name):
                continue
            if attempts >= 6:
                return
            attempts += 1
            source = f'审计表 {name}'
            rows = table.get('preview', [])[:PAGE_SIZE]
            if not any(_event(row) for row in rows):
                # Summary previews often omit the actor and action. Read at most
                # one projected page from a small source already in this catalog.
                fields = {k for k in table.get('cols', ()) if k.lower() in ALLOWED}
                keys = {k.lower() for k in fields}
                digest = tree.file_hashes.get(path)
                if (not digest or db.get('engine') not in ('SQLite', 'SQL 备份')
                        or path.lower().endswith('.gz') or not keys.intersection(ACCOUNT)
                        or not keys.intersection(WHEN) or not keys.intersection(ACTION)):
                    continue
                try:
                    if snapshot is None:
                        snapshot = _Snapshot(tree, path, digest, min(2*MIB, ceiling-tree.bytes))
                    rows = page_file(snapshot, path, db, index, 0, projection=fields)['preview']
                except (OSError, ValueError):
                    break
            _review(report, rows, source, path)


def collect(tree, report):
    """Called after ordinary data collection. Never join across tables, logs or sessions."""
    if report.get('mode') != 'deep':
        return
    ceiling = min(tree.bytes + 4*MIB, tree.limit)
    _database_samples(tree, report, ceiling)
    if not tree.allowed(GITLAB_AUDIT):
        return
    if tree.scope == '/' and not any(x.get('title') == 'GitLab' for x in report.get('items', ())):
        return
    try:
        raw = read_all(tree, GITLAB_AUDIT, min(2*MIB, ceiling-tree.bytes))
    except (OSError, ValueError):
        return
    rows = []
    for i, line in enumerate(io.BytesIO(raw)):
        if i >= 5000:
            break
        if i % 128 == 0:
            tree.check()
        if len(line) > 32768:
            continue
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(row, dict):
            rows.append({k: row[k] for k in ALLOWED if k in row})
    _review(report, rows, 'GitLab 当前审计日志的结构化事件', GITLAB_AUDIT)
