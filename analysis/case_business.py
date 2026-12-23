"""Read two business fields from a MySQL 5.7 redo log visible to the SFTP session.

This checks narrow, self-contained byte patterns, not a replay of transactions.
Only the nickname requested in the exercise is considered. Do not project other
user attributes, account names, free text, or binary records into a report.
"""
from __future__ import annotations

import re
import struct
from decimal import Decimal

from visibility import visible_value

MYSQL = '/root/mysql-master/data'
BLOCK = 512
FILE_HEADER = 4 * BLOCK
MIB = 1024 ** 2
NICK = '小雨末'.encode()
LOAN = '贷款'.encode()
# CCY's compact user record stores the country, calling code, phone, account
# and nickname together. Require the following binary field boundary as well.
CONTACT = re.compile(rb'CN\+86(1[3-9][0-9]{9})[A-Za-z][A-Za-z0-9_]{0,31}'
                     + NICK + rb'(?=\x80\x00\x00\x00)')
NOTICE = re.compile('贷款(?:统一)?利息(?:为)?'.encode() +
                    rb'([0-9]{1,3}(?:\.[0-9]{1,6})?)%')
USER_PATH = b'./CCY/im_user.ibd\0'
NOTICE_PATH = b'./CCY/im_system_group_notice.ibd\0'


def _entry(v):
    for _ in range(8):
        v = (v >> 1) ^ (0x82F63B78 if v & 1 else 0)
    return v


_CRC32C = tuple(map(_entry, range(256)))


def _valid_crc(block):
    if len(block) != BLOCK:
        return False
    crc = 0xFFFFFFFF
    for byte in block[:-4]:
        crc = _CRC32C[(crc ^ byte) & 255] ^ (crc >> 8)
    return (crc ^ 0xFFFFFFFF) == int.from_bytes(block[-4:], 'big')


def _start_lsn(header):
    if (not _valid_crc(header) or header[:4] != b'\0\0\0\1'
            or not header[16:].startswith(b'MySQL 5.7.')):
        return None
    lsn = int.from_bytes(header[8:16], 'big')
    return lsn if lsn and not lsn % BLOCK else None


def _payload(raw, start, lsn):
    block = raw[start:start + BLOCK]
    if not _valid_crc(block):
        return b''
    number, used = struct.unpack_from('>IH', block)
    # The log is circular. Exclude pages left from the preceding generation.
    expected = (lsn // BLOCK + (start - FILE_HEADER) // BLOCK + 1) & 0x3FFFFFFF
    if number & 0x7FFFFFFF != expected or not 12 <= used <= BLOCK:
        return b''
    return block[12:min(used, BLOCK - 4)]


def _positions(raw, key):
    start = FILE_HEADER
    for _ in range(4096):
        location = raw.find(key, start)
        if location < 0:
            return
        yield location
        start = location + len(key)
    raise ValueError('too many candidate records')


def _matches(raw, lsn, key, pattern, table):
    # Only within-block matches, with an adjacent table marker in the same
    # checksummed payload. No joins across record fragments or unrelated pages.
    last = -1
    for at in _positions(raw, key):
        start = at // BLOCK * BLOCK
        if start == last:
            continue
        last = start
        payload = _payload(raw, start, lsn)
        for match in pattern.finditer(payload):
            marker = payload.find(table, match.end(), match.end() + 128)
            if marker >= 0 and b'./CCY/' not in payload[match.end():marker]:
                yield start + 12 + match.start(), match


def _scan(raw):
    lsn = _start_lsn(raw[:BLOCK])
    if lsn is None or len(raw) % BLOCK:
        return
    phones = {}
    for at, match in _matches(raw, lsn, NICK, CONTACT, USER_PATH):
        phone = match[1].decode('ascii')
        phones.setdefault(phone, at + len(match[0]) - len(NICK))
    if len(phones) == 1:
        phone, offset = next(iter(phones.items()))
        if visible_value('mobile', phone) == phone:
            yield (51, '用户“小雨末”的手机号是多少？', phone,
                   f'在 MySQL 5.7 重做日志的 0x{offset:x} 处核对指定昵称。'
                   '同一校验通过的日志块内，CN+86、11 位手机号、账号和昵称连续，'
                   '紧邻 CCY/im_user 表标记。只显示该昵称唯一匹配的号码。', '已核实')

    rates = {}
    for at, match in _matches(raw, lsn, LOAN, NOTICE, NOTICE_PATH):
        rate = Decimal(match[1].decode('ascii'))
        if rate <= 100:
            # Duplicate copies of one sentence do not count as two notices.
            rates.setdefault(rate, {}).setdefault(match[0], at)
    if len(rates) == 1:
        rate, phrases = next(iter(rates.items()))
        value = format(rate.normalize(), 'f')
        offsets = '、'.join(f'0x{offset:x}' for offset in list(phrases.values())[:2])
        note = ('两种公告措辞的利率一致。' if len(phrases) > 1
                else '仅有一种公告措辞，需进一步核对。')
        yield (52, '平台公告中的贷款利息是百分之多少？', value,
               f'在 MySQL 5.7 重做日志 {offsets} 核对贷款利息与同块的 '
               f'CCY/im_system_group_notice 表标记，日志块校验通过。{note}'
               f'公告写作 {value}%。',
               '已核实' if len(phrases) > 1 else '待复核')


def _latest(tree):
    allowed = getattr(tree, 'allowed', lambda _: True)
    candidates = []
    # Only consider the two ordinary InnoDB log files of the exercise master.
    for i in (0, 1):
        path = f'{MYSQL}/ib_logfile{i}'
        if not allowed(path) or not tree.exists(path) or tree.isdir(path):
            continue
        size = tree.size(path)
        if size < FILE_HEADER + BLOCK or size % BLOCK:
            continue
        header = tree.read(path, BLOCK)
        lsn = _start_lsn(header)
        if lsn is not None:
            candidates.append((lsn, path, header, size))
    if candidates:
        return max(candidates)


def enrich_business(tree, report):
    """Append only supported business answers within the selected scope, in deep mode."""
    if report.get('mode') != 'deep':
        return report
    questions = report.setdefault('questions', [])
    if all(any(q.get('q', '').startswith(f'第 {i} 题 · ') for q in questions) for i in (51, 52)):
        return report
    try:
        limit = getattr(tree, 'limit', 1 << 40)
        if limit - getattr(tree, 'bytes', 0) < 2 * BLOCK:
            return report
        latest = _latest(tree)
        if not latest:
            return report
        _, path, header, size = latest
        available = limit - getattr(tree, 'bytes', 0)
        if size > min(getattr(tree, 'maxfile', 64 * MIB), 64 * MIB, available):
            return report
        raw = tree.read(path, size)
        if len(raw) != size or raw[:BLOCK] != header:
            return report
        for n, title, answer, method, status in _scan(raw):
            question = f'第 {n} 题 · {title}'
            if not any(q.get('q', '').startswith(f'第 {n} 题 · ') for q in questions):
                item = dict(q=question, a=answer, path=path, method=method, status=status)
                if n == 51:
                    item['sensitive'] = True
                questions.append(item)
    except (ValueError, OSError, struct.error):
        # SFTP cancellation and hard budget limits propagate to RemoteReader.
        pass
    return report
