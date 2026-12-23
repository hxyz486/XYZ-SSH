"""Bounded pmxcfs fallback. Seek past unrelated blobs, never copy the database.

Only the live B-tree under the known SQLite 'tree' schema is traversed. There
is no SQL execution, WAL replay, freelist scan or application of cluster data.
"""
import re
import struct

DB = '/var/lib/pve-cluster/config.db'
GUEST = re.compile(r'nodes/[A-Za-z0-9_][A-Za-z0-9._-]{0,126}/(?:qemu-server|lxc)/[1-9][0-9]{2,8}\.conf')


def _require(ok):
    if not ok:
        raise ValueError('invalid or unsupported pmxcfs catalog')


def _varint(data, pos):
    value = 0
    for i in range(9):
        _require(pos < len(data))
        b = data[pos]
        pos += 1
        if i == 8:
            return value * 256 + b, pos
        value = value * 128 + (b & 127)
        if b < 128:
            return value, pos
    raise ValueError('invalid varint')


def _size(tag):
    _require(tag not in (7, 10, 11))
    return (0, 1, 2, 3, 4, 6, 8, 8, 0, 0)[tag] if tag < 10 else (tag - 12) // 2


class _Catalog:
    def __init__(self, tree, fp):
        self.tree = tree
        self.fp = fp
        self.size = tree.size(DB)
        self.calls = 0
        self.spent = 0
        self.header = self.read(0, 100)
        _require(self.header[:16] == b'SQLite format 3\0' and self.header[20] == 0 and
                 self.header[56:60] == b'\0\0\0\1')
        self.page = int.from_bytes(self.header[16:18], 'big')
        _require(self.page in (512, 1024, 2048, 4096, 8192, 16384, 32768) and
                 self.size % self.page == 0 and self.size <= 32 * 1024**2)

    def read(self, offset, size):
        t = self.tree
        t.check()
        self.calls += 1
        self.spent += size
        _require(self.calls <= 1200 and self.spent <= 512 * 1024 and t.bytes + size <= t.limit
                 and 0 <= offset < offset + size <= self.size)
        t.requests += 1
        self.fp.seek(offset)
        data = self.fp.read(size)
        t.bytes += len(data)
        _require(len(data) == size)
        return data

    def rows(self, root, fields):
        pending, seen = [root], set()
        while pending:
            page = pending.pop()
            _require(page not in seen and 1 <= page <= self.size // self.page and len(seen) < 192)
            seen.add(page)
            base = (page - 1) * self.page
            head = base + (100 if page == 1 else 0)
            header = self.read(head, 8)
            n = int.from_bytes(header[3:5], 'big')
            _require(header[0] in (5, 13) and n <= 256)
            if header[0] == 5:
                pending.append(int.from_bytes(self.read(head + 8, 4), 'big'))
                head += 4
            if not n:
                continue
            _require(head + 8 + 2 * n <= base + self.page)
            cells = struct.unpack('>' + str(n) + 'H', self.read(head + 8, 2 * n))
            for cell in cells:
                start = base + cell
                _require(head + 8 + 2 * n <= start and cell + 4 <= self.page)
                prefix = self.read(start, 4)
                if header[0] == 5:
                    pending.append(int.from_bytes(prefix, 'big'))
                    continue
                length, i = _varint(prefix, 0)
                # The header length is a single byte for either known schema.
                while len(prefix) - i < 9 and all(b >= 128 for b in prefix[i:]):
                    _require(start + len(prefix) < base + self.page)
                    prefix += self.read(start + len(prefix), 1)
                inode, j = _varint(prefix, i)
                pos = start + j
                hsize = self.read(pos, 1)[0]
                _require(fields < hsize <= 64 and hsize <= length)
                h = self.read(pos + 1, hsize - 1)
                tags, i = [], 0
                while i < len(h):
                    tag, i = _varint(h, i)
                    tags.append(tag)
                sizes = [_size(tag) for tag in tags]
                _require(len(tags) == fields and sum(sizes) == length - hsize)
                count = sum(sizes[:-1])
                # An overflowing SQLite record has only its prefix on this page.
                # Never chase overflow links or mistake their pointers for data.
                local = length
                if length > self.page - 35:
                    floor = (self.page - 12) * 32 // 255 - 23
                    extra = floor + (length - floor) % (self.page - 4)
                    local = extra if extra <= self.page - 35 else floor
                _require(0 < count <= 512 and hsize + count <= local and pos + local <= base + self.page)
                meta = self.read(pos + hsize, count)
                values, i = [], 0
                for tag, size in zip(tags[:-1], sizes):
                    v = meta[i:i+size]
                    i += size
                    if tag in (8, 9):
                        values.append(tag - 8)
                    elif tag >= 13 and tag % 2:
                        values.append(v.decode('utf-8'))
                    elif tag <= 6:
                        values.append(int.from_bytes(v, 'big', signed=True))
                    else:
                        raise ValueError('invalid metadata')
                end = pos + length
                blob = (end - sizes[-1], sizes[-1]) if local == length else None
                yield inode, values, blob

    def files(self):
        catalog = list(self.rows(1, 5))
        entry, = [(v, b) for _, v, b in catalog if v[:3] == ['table', 'tree', 'tree']]
        row, sql = entry
        _require(sql and isinstance(row[3], int) and sql[1] <= 4096)
        schema = self.read(*sql).decode('utf8').lower()
        cols = [part.strip().split()[0] for part in schema.partition('(')[2].split(',') if part.strip()]
        _require(cols == ['inode', 'parent', 'version', 'writer', 'mtime', 'type', 'name', 'data'])
        rows = {}
        for inode, values, blob in self.rows(row[3], 8):
            _, parent, _, _, mtime, kind, name = values
            _require(all(isinstance(x, int) for x in (parent, mtime, kind)) and isinstance(name, str))
            if re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}', name):
                rows[inode] = (parent, kind, name, blob, mtime)
        result = {}
        for parent, kind, name, blob, mtime in rows.values():
            if kind != 8 or not (name == 'storage.cfg' or re.fullmatch(r'[1-9][0-9]{2,8}\.conf', name)):
                continue
            parts = [name]
            while parent and parent in rows and len(parts) < 4:
                parent, dtype, dirname, _, _ = rows[parent]
                _require(dtype == 4)
                parts.insert(0, dirname)
            key = '/'.join(parts)
            if parent or not (GUEST.fullmatch(key) or key == 'storage.cfg'):
                continue
            text = self.read(*blob).decode('utf8', 'replace') if blob and blob[1] else ''
            result['/etc/pve/' + key] = (text, mtime)
        _require(self.read(0, 100) == self.header)
        return result


def read_catalog(tree):
    if not tree.allowed(DB) or not tree.exists(DB) or tree.isdir(DB):
        return {}
    if tree.allowed(DB + '-wal') and tree.exists(DB + '-wal') and tree.size(DB + '-wal') > 0:
        raise ValueError('unapplied cluster database WAL')
    with tree.sftp.open(DB, 'rb') as fp:
        return _Catalog(tree, fp).files()
