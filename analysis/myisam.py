"""Bounded MyISAM inventory. Read index state, never the keys or deleted rows."""
from collections import defaultdict
import posixpath as pp
import re
from typing import NamedTuple

from records import db, table, be


def require(condition):
    if not condition:
        raise ValueError('物理结构或计数不一致')


def little(data, start, width):
    require(0 <= start <= len(data) - width)
    return int.from_bytes(data[start:start+width], 'little')


class Field(NamedTuple):
    name: str
    kind: int
    width: int
    flags: int
    offset: int


def columns(data, *, extended=False):
    """Check the MySQL 5.x binary FRM field directory before using any name."""
    require(data[:3] in (b'\xfe\x01\x09', b'\xfe\x01\x0a'))
    if extended and data[64:67] != b'//\x00':
        extra = little(data, 4, 2)
        require(0 < extra <= 4096 and little(data, 6, 2) == 68+extra)
        form = little(data, 64+extra, 4)
        require(little(data, 10, 4) == len(data) and 68+extra < form < len(data)-288)
    else:
        require(data[64:67] == b'//\x00')
        form = little(data, 67, 4)
    count = little(data, form+258, 2)
    start = form + 288 + little(data, form+260, 2)
    end = start + 17 * count
    n = little(data, form+268, 2)
    require(0 < count <= 1024 and 3 <= n <= 65535 and end+n <= len(data))
    names = data[end:end+n]
    require(names.startswith(b'\xff') and names.endswith(b'\xff\x00'))
    names = names[1:-2].split(b'\xff')
    require(len(names) == count and len(set(names)) == count)
    fields = []
    for i, raw in enumerate(names):
        key = raw.decode('utf8')
        require(re.fullmatch(r'[\w$.-]{1,64}', key))
        rec = start + 17*i
        fields.append(Field(key, data[rec+13], little(data, rec+3, 2),
                            little(data, rec+8, 2), little(data, rec+5, 3)))
    return fields


class Header(NamedTuple):
    rows: int
    deleted: int
    blocks: int
    length: int
    base: int
    options: int
    open_count: int


def header(data, index_size, data_size):
    require(len(data) >= 84 and data[:4] == b'\xfe\xfe\x07\x01')
    length, base = be(data, 6, 2), be(data, 12, 2)
    require(be(data, 8, 2) == 176 and be(data, 10, 2) == 100)
    require(176 <= base <= length-100 and length <= index_size)
    require(not (data[26] & 6))
    rows, deleted, blocks = (be(data, i, 8) for i in (28, 36, 44))
    require(be(data, 60, 8) == index_size and be(data, 68, 8) == data_size)
    require(rows + deleted <= blocks <= data_size and be(data, 76, 8) <= data_size)
    require(bool(blocks) == bool(data_size))
    return Header(rows, deleted, blocks, length, base, be(data, 4, 2), be(data, 24, 2))


def catalog(tree, folder, budget):
    files = defaultdict(dict)
    for path in tree.files(folder):
        stem, ext = pp.splitext(pp.basename(path))
        if not stem or stem.startswith(('.', '#')) or ext.lower() not in ('.myd','.myi','.frm'):
            continue
        ext = ext.lower()
        # A case-sensitive server may contain ambiguous extension variants.
        files[stem][ext] = path if ext not in files[stem] else None
    tables = []
    for name, paths in sorted(files.items()):
        index, data = paths.get('.myi'), paths.get('.myd')
        if not (index and data):
            continue
        if len(tables) >= 300:
            break
        row = table(name, path=index, note='文件对可见，未核实索引头。')
        tables.append(row)
        if budget[0] < 96 or getattr(tree, 'requests', 0) > 14500:
            continue
        try:
            budget[0] -= 96
            state = header(tree.read(index, 96), tree.size(index), tree.size(data))
        except (ValueError, OSError):
            row['note'] = '索引头、打开状态或文件长度未通过校验，不推算记录数。'
            continue
        row.update(rows=state.rows, note='索引头记录数，删除块不计入。')
        if state.open_count:
            row['note'] += ' 打开计数非零，可能未正常关闭，按快照参考。'
        frm = paths.get('.frm')
        if not frm or not getattr(tree, 'deep', True):
            continue
        try:
            size = tree.size(frm)
            if 0 < size <= min(128*1024, budget[0]):
                budget[0] -= size
                row['cols'] = [f.name for f in columns(tree.read(frm, size))]
        except (ValueError, OSError):
            pass
    if tables:
        return db('MyISAM', pp.basename(folder) or '数据目录', folder, tables,
                  '按同名 MYI 和 MYD 文件配对，核对索引头及文件长度。深入分析另读 FRM 字段。'
                  '最多列出 300 张表。离线计数不保证与运行中服务一致。')
