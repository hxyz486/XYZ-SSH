"""Read-only operations within one explicitly selected SFTP file or directory."""
from collections import deque
import hashlib
import posixpath as pp
import re
import stat
import threading
import time
import unicodedata

from file_editor import EditorError, _decode, _regular
from visibility import HIDDEN, protected_column, protected_table, visible_value

MIB = 1024**2
MAX_HASH = 2 * 1024 * MIB
MAX_TEXT = MIB
MAX_TOTAL = 24 * MIB
MAX_DIRS = 240
MAX_ENTRIES = 8000
MAX_HITS = 200
MAX_DEPTH = 12
TEXT = frozenset((
    '.txt', '.md', '.rst', '.log', '.csv', '.tsv', '.json', '.jsonl', '.ndjson', '.xml',
    '.html', '.htm', '.xhtml', '.css', '.scss', '.sass', '.less', '.vue', '.svelte',
    '.js', '.mjs', '.cjs', '.jsx', '.ts', '.tsx', '.php', '.phtml', '.py', '.java',
    '.jsp', '.rb', '.go', '.cs', '.kt', '.scala', '.rs', '.c', '.h', '.cpp', '.hpp',
))
SYSTEM = frozenset(('proc', 'sys', 'dev', 'run', 'selinux', 'sysfs', 'procfs'))
EXCLUDE = frozenset(('etc', 'boot', 'lost+found', 'vendor', 'node_modules',
                     'overlay2', 'keyrings', 'credentials', 'auth', 'ssl', 'private',
                     'keystore', 'certs', 'config', 'secrets', 'shadow', 'gshadow',
                     'authorized_keys', 'known_hosts', 'docker.sock', 'history', 'secure'))
CONTROL = re.compile(r'[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ud800-\udfff\ufeff]')
PRIVATE = re.compile(
    r'pass(?:word|wd|phrase|code)|credential|cookie|token|secret|api[_ -]?key|private[_ -]?key|'
    r'keyring|keystore|session[_ -]?id|authorization|bearer|(?:^|[\W_])(?:pwd|auth|key|otp|'
    r'pass|ssh|id[_-](?:rsa|dsa|ed25519|ecdsa)|dotenv|env|pem|p12|pfx|p7b|jks|crt|kdbx|'
    r'ovpn|netrc|htpasswd|shadow)(?=$|[\W_])|密码|口令|令牌|凭据|私钥|秘钥|密钥|验证码|助记词',
    re.I)
OPAQUE = re.compile(r'[A-Za-z0-9_/+-]{32,}|[a-z]{2,10}://[^\s/]{1,128}:[^\s/]{1,128}@', re.I)
CONFIG = re.compile(
    r'(?:^|[._-])(?:db(?=[._-])|database|datasource|dbconfig|config(?:uration)?|settings?|connections?|'
    r'conn|appsettings|environment|keystores?|certificates?|oauth|kubeconfig|npmrc|'
    r'mysql|postgres(?:ql)?|redis|mongodb|vault|id_rsa)(?:[._-]|$)|'
    r'^application(?:[._-].*)?\.(?:xml|json)$|(?:database|db|app)config|config\.(?:php|js|py|json|xml)$',
    re.I)
PRIVATE_CONTENT = re.compile(
    r'(?:access|auth|signing|encryption|master|client|private|public)[._ -]?(?:key|secret)|'
    r'(?:session|auth|api)[._ -]?(?:id|code)|connection[._ -]?strings?|'
    r'(?:^|[\W_])(?:salt|jwt|oauth|csrf|nonce|passwd|dsn|ssh|otp|jdbc|odbc|db_(?:host|user|pass)|'
    r'mysql|pgsql|postgres(?:ql)?|redis|mongo(?:db)?)(?=$|[\W_])|'
    r'-----BEGIN |\\u00[0-7][0-9a-f]|\\x[0-7][0-9a-f]|&#(?:x[0-7][0-9a-f]|\d{1,3});', re.I)
CHANGED = '文件在读取期间发生变化或读取不完整，结果已丢弃。'


class InspectError(Exception):
    """Only fixed local messages leave this module on failure."""


class _Limit(Exception):
    pass


def _private(text):
    key = unicodedata.normalize('NFKC', text)
    return (PRIVATE.search(key) or OPAQUE.search(key) or protected_column(key)
            or protected_table(key) or visible_value('text', key) == HIDDEN)


def _component(name, search):
    if (not isinstance(name, str) or not 0 < len(name) <= 255 or name in ('.', '..')
            or '/' in name or '\\' in name or CONTROL.search(name)):
        return False
    key = unicodedata.normalize('NFKC', name).lower()
    if key in SYSTEM:
        return False
    return not search or (not key.startswith('.') and key not in EXCLUDE
                          and not CONFIG.search(key) and not _private(key))


def _validate(path, search):
    if (not isinstance(path, str) or not path.startswith('/') or len(path) > 1024
            or path.count('/') > 48 or path != '/' and
            not all(_component(name, search) for name in path[1:].split('/'))):
        raise InspectError('请选择可用的绝对路径，不支持虚拟目录、受保护的搜索路径或路径跳转。')


class _Task:
    def __init__(self, sftp, stop, progress, seconds):
        self.sftp = sftp
        self.stop = stop
        self.progress = progress
        self.end = time.monotonic() + seconds
        self.last = None
        self.check()
        channel = sftp.get_channel()
        channel.settimeout(12)
        # The per-read timeout alone cannot stop a stream of slow partial replies.
        self.timer = None
        if hasattr(channel, 'close'):
            self.timer = threading.Timer(seconds, channel.close)
            self.timer.daemon = True
            self.timer.start()

    def check(self):
        if self.stop.is_set():
            raise InspectError('已停止本次操作。')
        if time.monotonic() >= self.end:
            raise _Limit('已达到时间上限。')

    def update(self, message, final=False):
        self.check()
        now = time.monotonic()
        if final or self.last is None or now-self.last >= 0.25:
            self.last = now
            self.progress(message)
            self.check()


def _metadata(attrs):
    return tuple(getattr(attrs, key, None) for key in
                 ('st_mode', 'st_uid', 'st_gid', 'st_size', 'st_mtime', 'st_ino'))


def _read(task, path, attrs, consume):
    """Never finalize an operation until size, EOF, path and metadata agree."""
    sftp = task.sftp
    before = _metadata(attrs)
    size = attrs.st_size
    if type(attrs.st_mtime) not in (int, float):
        raise InspectError('缺少文件修改时间，无法验证文件是否变化。')
    task.check()
    with sftp.open(path, 'rb') as stream:
        if sftp.normalize(path) != path:
            raise InspectError(CHANGED)
        if size > MIB and hasattr(stream, 'prefetch'):
            stream.prefetch(size, max_concurrent_requests=8)
        done = 0
        while done < size:
            task.check()
            chunk = stream.read(min(128 * 1024, size-done))
            if not chunk or len(chunk) > size-done:
                raise InspectError(CHANGED)
            done += len(chunk)
            consume(chunk, done)
        if stream.read(1) != b'':
            raise InspectError(CHANGED)
    task.check()
    if _metadata(_regular(sftp, path)) != before:
        raise InspectError(CHANGED)
    task.check()


def _hash(task, path):
    attrs = _regular(task.sftp, path)
    size = attrs.st_size
    if size > MAX_HASH:
        raise InspectError('单次完整性校验支持最大 2 GiB 的普通文件。')
    hashes = {'MD5':hashlib.md5(usedforsecurity=False), 'SHA-1':hashlib.sha1(usedforsecurity=False),
              'SHA-256':hashlib.sha256()}

    def consume(data, done):
        for digest in hashes.values():
            digest.update(data)
        task.update(f'正在校验文件 · {done:,} / {size:,} 字节')

    task.update(f'正在校验文件 · 0 / {size:,} 字节')
    _read(task, path, attrs, consume)
    task.update(f'已读取 {size:,} 字节。', final=True)
    return dict(action='hash', path=path, size=size, mtime=attrs.st_mtime,
                hashes={k:v.hexdigest().upper() for k,v in hashes.items()},
                message='已完整读取文件，读取前后的文件大小和修改时间一致。')


def _directory(task, path):
    current = ''
    for part in path[1:].split('/'):
        task.check()
        current += '/' + part
        if not stat.S_ISDIR(task.sftp.lstat(current).st_mode or 0):
            raise InspectError('请选择普通目录，不支持符号链接。')
    if task.sftp.normalize(path) != path:
        raise InspectError('无法核对目录路径。')


def _first_match(raw, pattern):
    text = _decode(bytes(raw), False)
    if not text:
        return None
    # Treat source and structured documents as inert text. Inspect the entire
    # file for protected markers, not only the line containing the query.
    normalized = unicodedata.normalize('NFKC', text.value)
    if PRIVATE.search(normalized) or PRIVATE_CONTENT.search(normalized) or OPAQUE.search(normalized):
        return None
    match = pattern.search(text.value)
    if not match:
        return {}
    start = text.value.rfind('\n', 0, match.start())+1
    end = text.value.find('\n', match.end())
    line = text.value[start:end if end >= 0 else len(text.value)]
    if len(line) > 4096 or visible_value('text', line) != line or CONTROL.search(line.replace('\t', '')):
        return None
    left = max(0, match.start()-start-38)
    right = match.end()-start+38
    snippet = ('…' if left else '') + ' '.join(line[left:right].split()) + ('…' if right < len(line) else '')
    return dict(line=1+text.value.count('\n', 0, start), snippet=snippet.replace('<', '‹').replace('>', '›'))


def _search(task, action, root, query):
    pattern = re.compile(re.escape(query), re.I)
    content = action == 'content'
    queue = deque([(root, 0)])
    results = []
    count = folders = skipped = limited = errors = used = 0
    reason = ''
    try:
        while queue:
            if folders >= MAX_DIRS:
                raise _Limit(f'已达到 {MAX_DIRS} 个目录上限。')
            folder, depth = queue.popleft()
            task.update(f'已检查 {folders} 个目录、{count} 项，命中 {len(results)} 项。')
            entries, truncated = [], False
            try:
                _directory(task, folder)
                folders += 1
                # Use a single outstanding READDIR so a capped directory has
                # no pipelined replies when we inspect its first entries.
                for attrs in task.sftp.listdir_iter(folder, read_aheads=1):
                    task.check()
                    if count + len(entries) >= MAX_ENTRIES:
                        truncated = True
                        break
                    entries.append(attrs)
                    if len(entries) % 128 == 0:
                        task.update(f'已列出 {count+len(entries)} 项，命中 {len(results)} 项。')
            except (OSError, EOFError, UnicodeError, InspectError):
                task.check()
                if folder == root:
                    raise InspectError('无法读取所选目录，请检查路径、权限和链接。') from None
                errors += 1
                continue
            for attrs in entries:
                count += 1
                task.check()
                name, mode = attrs.filename, attrs.st_mode or 0
                directory = stat.S_ISDIR(mode)
                if not (directory or stat.S_ISREG(mode)) or not _component(name, True):
                    skipped += 1
                    continue
                path = pp.join(folder, name)
                if len(path) > 1024 or path.count('/') > 48:
                    limited += 1
                    continue
                if directory:
                    if depth < MAX_DEPTH:
                        queue.append((path, depth+1))
                    else:
                        limited += 1
                if content:
                    if directory:
                        continue
                    if pp.splitext(name)[1].lower() not in TEXT:
                        skipped += 1
                        continue
                    if type(attrs.st_size) is not int or not 0 <= attrs.st_size <= MAX_TEXT:
                        limited += 1
                        continue
                    if used + attrs.st_size > MAX_TOTAL:
                        raise _Limit('已达到正文读取总量上限。')
                    try:
                        fresh = _regular(task.sftp, path)
                        if _metadata(fresh) != _metadata(attrs):
                            raise InspectError(CHANGED)
                        used += fresh.st_size
                        data = bytearray()
                        _read(task, path, fresh, lambda block, n: data.extend(block))
                    except (OSError, EOFError, UnicodeError, EditorError, InspectError):
                        task.check()
                        errors += 1
                        continue
                    match = _first_match(data, pattern)
                    task.update(f'已检查 {count} 项，读取 {used:,} 字节，命中 {len(results)} 项。')
                    if not match:
                        skipped += int(match is None)
                        continue
                elif not pattern.search(name):
                    continue
                else:
                    match = {}
                results.append(dict(name=name, path=path, dir=directory, link=False,
                                    mode=stat.filemode(mode), size=attrs.st_size,
                                    mtime=attrs.st_mtime, **match))
                if len(results) >= MAX_HITS:
                    raise _Limit(f'仅显示前 {MAX_HITS} 条结果。')
            if truncated or (queue and count >= MAX_ENTRIES):
                raise _Limit(f'已达到 {MAX_ENTRIES} 个目录项上限。')
        task.check()
    except _Limit as limit:
        reason = str(limit)
    scope = '普通文本，每文件仅列首个匹配行' if content else '文件和目录名称'
    message = (f'所选目录及子目录 · {scope}。检查 {folders} 个目录、{count} 项，命中 {len(results)} 项。'
               f'跳过 {skipped} 项，超出大小或深度限制 {limited} 项，读取失败或变化 {errors} 项。' + reason)
    return dict(action=action, path=root, query=query, items=results,
                partial=bool(reason or limited or errors), message=message)


def inspect_files(sftp, m, stop, progress):
    """One request on its own SFTP channel. No remote commands or writes."""
    if not isinstance(m, dict) or m.get('action') not in ('name', 'content', 'hash'):
        raise InspectError('不支持的文件检查请求。')
    action, path, query = m['action'], m.get('path'), m.get('query', '')
    _validate(path, action != 'hash')
    if action != 'hash' and (not isinstance(query, str) or not 0 < len(query) <= 128
                             or not query.strip() or CONTROL.search(query) or _private(query)):
        raise InspectError('请输入 1 至 128 个字符的单行普通关键词，不支持搜索认证材料。')
    task = None
    try:
        task = _Task(sftp, stop, progress, 300 if action == 'hash' else 60)
        if action == 'hash':
            return _hash(task, path)
        return _search(task, action, path, query)
    except InspectError:
        raise
    except _Limit:
        raise InspectError('校验超时，未生成完整性校验值。') from None
    except EditorError:
        raise InspectError('请选择常规文件，不支持符号链接或特殊文件。') from None
    except Exception:
        if stop.is_set():
            raise InspectError('已停止本次操作。') from None
        raise InspectError('文件检查未完成，请核对 SFTP 连接、路径及访问权限。') from None
    finally:
        if task and task.timer:
            task.timer.cancel()
