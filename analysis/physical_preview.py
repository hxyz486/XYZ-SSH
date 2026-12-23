"""Read-only, typed pages over a verified physical file snapshot.

Keep the file and decoding plan, never a materialized copy of every row.
No transaction replay, deleted records or dereferencing external fields.
"""
import hashlib
import io
import posixpath as pp
import re
import struct
from datetime import datetime, timedelta
from itertools import islice

from myisam import columns, header, little, require
from payment_info import _extract
from records import be, pg_name, pg_records, innodb_name
from visibility import protected_column, protected_table, visible_value
from viewer.viewer_export import orders_from_bytes, KNOWN, MAX_TABLE

PAGE_SIZE = 50
MIB = 1024 ** 2
TABLE_BYTES = 96 * MIB


def business(key):
    return bool(key) and not protected_column(key)


def supported(db, t):
    if t.get('rows') == 0 or protected_table(t['name']):
        return False
    root, path = db['path'], t.get('path', '')
    if not root.startswith('/') or (pp.dirname(path) != root and not (root == path and path.endswith('/outbound_order.ibd'))):
        return False
    if db['engine'] == 'PostgreSQL 14':
        return bool(re.search(r'/base/[0-9]{1,10}$', root) and re.fullmatch(r'[0-9]{1,10}', pp.basename(path)))
    if db['engine'] == 'MyISAM':
        return path.lower().endswith('.myi') and pp.basename(path)[:-4] == t['name']
    return db['engine'] == 'InnoDB' and path.lower().endswith('.ibd') and innodb_name(path) == t['name']


def read(tree, path, limit):
    n = tree.size(path)
    require(0 <= n <= limit)
    raw = tree.read(path, n)
    require(len(raw) == n)
    return raw


class PhysicalView:
    def __init__(self, tree, db, index):
        t = db['tables'][index]
        require(supported(db, t))
        self.index = index
        path = t['path']
        if db['engine'] == 'PostgreSQL 14':
            path, data, names, keys, read_rows = postgres(tree, db['path'], t)
            basis = 'PostgreSQL 14 堆页，按元组标志筛选，未验证事务可见性。'
        elif db['engine'] == 'MyISAM':
            path, data, names, keys, read_rows = myisam(tree, t)
            basis = 'MyISAM 物理记录，已核对活动块和索引计数。'
        elif t['name'] == 'outbound_order' and not tree.exists(path[:-4]+'.frm'):
            data = read(tree, path, MAX_TABLE)
            records = orders_from_bytes(data, t.get('rows'))
            names = keys = list(KNOWN)
            read_rows = lambda check: iter(records)
            basis = '已交叉核对出库表的主键与时间索引。'
        else:
            path, data, names, keys, read_rows = innodb(tree, t)
            basis = 'InnoDB 聚簇索引，跳过删除标记，未重放事务日志。'
        self.digest = hashlib.sha256(data).hexdigest()
        if path == t['path'] and t.get('sourceSha256') and t['sourceSha256'] != self.digest:
            raise Changed()
        if t.get('cols') and set(t['cols']) != set(names):
            raise Changed()
        self.keys = [k for k in keys if business(k)]
        require(self.keys and len(set(self.keys)) == len(self.keys))
        self.read_rows = read_rows
        self.expected = t.get('rows')
        self.meta = dict(index=index, samplePath=path, sourceSha256=self.digest, allCols=names,
                         cols=self.keys, hiddenCols=[k for k in names if protected_column(k)],
                         unavailableCols=[k for k in names if business(k) and k not in self.keys],
                         pageSize=PAGE_SIZE, note=basis+' 仅显示可核对的字段，未解析的值以「—」标记。')

    def records(self, check):
        for n, row in enumerate(self.read_rows(check)):
            if n % 128 == 0:
                check()
            yield {k: visible_value(k, row[k]) for k in self.keys if k in row}

    def page(self, page, check):
        offset = page * PAGE_SIZE
        rows = list(islice(self.records(check), offset, offset + PAGE_SIZE + 1))
        require(page == 0 or rows)
        more = len(rows) > PAGE_SIZE
        result = dict(self.meta, preview=rows[:PAGE_SIZE], more=more, page=page, empty=not rows)
        if not more:
            result.update(totalRows=offset + len(rows), maxPages=page+1)
        elif self.expected is not None and self.expected > offset + PAGE_SIZE:
            result['maxPages'] = (self.expected + PAGE_SIZE - 1) // PAGE_SIZE
        return result


def sample(tree, db, index):
    return PhysicalView(tree, db, index).page(0, tree.check)


class Changed(ValueError):
    pass


def pg_catalog(tree, path):
    cache = getattr(tree, "pg_catalog_cache", None)
    if cache is not None and path in cache:
        yield from cache[path]
        return
    data = read(tree, path, 12*MIB)
    require(len(data) % 8192 == 0)
    entries = []
    for i, rec in enumerate(pg_records(io.BytesIO(data), len(data)//8192)):
        if not i % 512:
            tree.check()
        if cache is not None:
            entries.append(rec)
        yield rec
    if cache is not None:
        cache[path] = entries


def postgres(tree, root, t):
    path = t['path']
    expected = int(pp.basename(path))
    matches = []
    for rec in pg_catalog(tree, root+'/1259'):
        if len(rec) < 118 or rec[115] != ord('r') or little(rec, 88, 4) != expected:
            continue
        if pg_name(rec) == t['name'].split('.')[-1]:
            matches.append((little(rec, 0, 4), little(rec, 116, 2)))
    require(len(matches) == 1)
    oid, count = matches[0]
    require(0 < count <= 1600)
    attrs = {}
    for rec in pg_catalog(tree, root+'/1249'):
        if len(rec) < 102 or little(rec, 0, 4) != oid:
            continue
        num = struct.unpack_from('<h', rec, 78)[0]
        if num < 1:
            continue
        require(num not in attrs and num <= count)
        name = '' if rec[101] else pg_name(rec)
        typ = little(rec, 68, 4)
        width = struct.unpack_from('<h', rec, 76)[0]
        align = {99:1,115:2,105:4,100:8}.get(rec[93])
        require(align and (width == -1 or width > 0))
        attrs[num] = name, typ, width, align
    require(len(attrs) == count)
    fields = [attrs[i] for i in range(1, count+1)]
    names = [f[0] for f in fields if f[0]]
    require(len(names) == len(set(names)))
    data = read(tree, path, TABLE_BYTES)
    require(len(data) % 8192 == 0 and not tree.exists(path+'.1'))
    keys = [name for name, typ, width, _ in fields if business(name) and
            (typ in (16,20,21,23,1114,1184) or typ in (25,1042,1043) and width == -1)]
    def records(check):
        for n, rec in enumerate(pg_records(io.BytesIO(data), len(data)//8192, with_header=True)):
            if n % 128 == 0:
                check()
            yield pg_row(rec, fields)
    return path, data, names, keys, records


def pg_row(record, fields):
    count = little(record, 18, 2) & 2047
    nullable = record[20] & 1
    pos = record[22]
    require(0 < count <= len(fields) and 23 + (count+7)//8*nullable <= pos <= len(record) and pos%8 == 0)
    row = {}
    for i, (name, typ, width, align) in enumerate(fields[:count]):
        keep = business(name)
        if nullable and not record[23+i//8] & (1 << (i%8)):
            if keep:
                row[name] = None
            continue
        require(pos < len(record))
        if width > 0 or not record[pos]:
            pos = (pos + align-1) & -align
        require(pos < len(record))
        if width > 0:
            end = pos+width
            require(end <= len(record))
            if keep and (typ, width) in ((20,8),(21,2),(23,4)):
                row[name] = int.from_bytes(record[pos:end], 'little', signed=True)
            elif keep and (typ, width) == (16,1):
                require(record[pos] <= 1)
                row[name] = bool(record[pos])
            elif keep and typ in (1114,1184) and width == 8:
                us = struct.unpack_from('<q',record,pos)[0]
                dt = datetime(2000,1,1)+timedelta(microseconds=us)
                row[name] = dt.isoformat(' ') + (' UTC' if typ==1184 else '')
        else:
            first = record[pos]
            if first == 1:
                require(pos+18 <= len(record) and record[pos+1] == 18)
                pos += 18
                continue
            start = pos + (1 if first&1 else 4)
            end = pos + (first>>1 if first&1 else little(record,pos,4)>>2)
            require(start <= end <= len(record))
            if keep and typ in (25,1042,1043) and (first&1 or not first&2) and end-start <= 65536:
                row[name] = record[start:end].decode('utf8')
        pos = end
    require(pos == len(record))
    return row


INT_WIDTHS = {1:1, 2:2, 3:4, 8:8, 9:3}


def mysql_value(field, raw, clustered):
    if field.kind in INT_WIDTHS:
        require(len(raw) == INT_WIDTHS[field.kind])
        signed = bool(field.flags & 1)
        if not clustered:
            return int.from_bytes(raw, 'little', signed=signed)
        value = int.from_bytes(raw, 'big')
        return value - (1 << (8*len(raw)-1)) if signed else value
    require(field.kind == 15 and len(raw) <= field.width)
    return raw.decode('utf8')


def cluster_prefix(page, offset, bound, fields, pk_count=1):
    # Decode only the typed prefix. Stop at the first unsupported storage type.
    nullable = sum(bool(f.flags & 0x8000) for f in fields)
    ptr = offset - 6 - (nullable+7)//8
    require(ptr >= 119 and not page[offset-5] & 0xc0)
    bit = 0
    pos = offset
    row = {}
    for i, field in enumerate(fields):
        if i == pk_count:
            pos += 13  # DB_TRX_ID and DB_ROLL_PTR
        keep = business(field.name)
        if field.flags & 0x8000:
            missing = page[offset-6-bit//8] & (1 << (bit%8))
            bit += 1
            if missing:
                if keep:
                    row[field.name] = None
                continue
        uuid = i < pk_count and field.kind == 254 and field.width == 96 and field.name == 'id'
        if field.kind == 15 or uuid:
            require(ptr >= 120)
            width = page[ptr]
            ptr -= 1
            if field.width > 255 and width & 128:
                require(not width & 64 and ptr >= 120)
                width = (width & 63)*256 + page[ptr]
                ptr -= 1
            require(width <= field.width)
        elif field.kind in INT_WIDTHS:
            width = INT_WIDTHS[field.kind]
        else:
            break
        require(pos+width <= bound)
        if keep:
            raw = page[pos:pos+width]
            if uuid:
                require(re.fullmatch(b'[0-9a-f]{32}',raw))
                row[field.name] = raw.decode('ascii')
            else:
                row[field.name] = mysql_value(field,raw,True)
        pos += width
    return row


def root_records(page, number, kind, index):
    require(len(page) == 16384 and be(page,4,4) == number and be(page,24,2) == kind)
    require(be(page,66,8) == index and be(page,64,2) == 0 and page[8:16] == b'\xff'*8)
    bound = be(page,40,2)
    require(120 <= bound <= 16376 and be(page,42,2)&0x8000 and be(page,54,2) <= 256)
    off = 99
    for _ in range(be(page,54,2)):
        off = (off+be(page,off-2,2))%16384
        require(127 <= off < bound)
        if not page[off-5]&32:
            yield off
    require((off+be(page,off-2,2))%16384 == 112)


def indexed_text(data, frm, key, fields):
    # MariaDB INSTANT rows may have different physical layouts after ALTER.
    # Use only paired, complete, single-column indexes with the same UUID set
    # as the active primary records. Do not decode the variable primary payload.
    require(frm[key] >= 3 and len(data) >= 6*16384)
    indexed = []
    for n in range(3):
        pos = key+6+17*n
        col = (little(frm,pos+8,2)&0x3fff)-1
        require(frm[pos+4] == 1 and 0 <= col < len(fields))
        f = fields[col]
        require(little(frm,pos+15,2) == f.width and not f.flags & 0x8000)
        indexed.append(f)
    pk, *secondary = indexed
    require(pk.kind == 254 and pk.width == 96 and pk.name == 'id')
    require({f.name for f in secondary} == {'username','email'} and all(f.kind==15 for f in secondary))
    root = data[3*16384:4*16384]
    idx = be(root,66,8)
    offsets = list(root_records(root,3,18,idx))
    require(offsets and root[offsets[0]-5]&16)
    active = {}
    for off in offsets[1:]:
        ident = root[off:off+32]
        require(root[off-3]&7 in (0,4) and re.fullmatch(b'[0-9a-f]{32}',ident) and ident not in active)
        active[ident] = off
    bounds = sorted(offsets)+[be(root,40,2)]
    values = {ident:{} for ident in active}
    for n,field in enumerate(secondary,1):
        page = data[(3+n)*16384:(4+n)*16384]
        for off in root_records(page,3+n,0x45bf,idx+n):
            length = page[off-6]
            require(page[off-3]&7 == 0 and page[off-7] == 32 and 0 < length <= min(field.width,127))
            end = off+length
            require(end+32 <= be(page,40,2))
            ident = page[end:end+32]
            require(ident in active and field.name not in values[ident])
            start = active[ident]
            raw = page[off:end]
            require(raw in root[start+45:bounds[bounds.index(start)+1]])
            if field.name == 'email':
                require(raw.count(b'@') == 1)
            values[ident][field.name] = raw.decode('utf8')
    require(all(len(v)==2 for v in values.values()))
    return list(values.values())


def innodb(tree, t):
    path = t['path']
    frm = read(tree, path[:-4]+'.frm', 128*1024)
    fields = columns(frm,extended=True)
    # Legacy FRM with a single integer PRIMARY key as its first column.
    key = little(frm, 6, 2)
    keys, parts = frm[key:key+2]
    names = key + 6 + keys*8 + parts*9
    require(0 < keys < 128 and frm[names:names+9] == b'\xffPRIMARY\xff')
    nkey = frm[key+10]
    require(1 <= nkey <= min(parts,16))
    primary = []
    for i in range(nkey):
        pos = key+14+9*i
        col = (little(frm,pos,2)&0x3fff)-1
        require(0 <= col < len(fields) and fields[col] not in primary)
        f = fields[col]
        require(not f.flags & 0x8000)
        width = INT_WIDTHS.get(f.kind, f.width)
        require(width == little(frm,pos+7,2) and
                (f.kind in INT_WIDTHS or f.kind == 15 or f.kind == 254 and f.name == 'id' and width == 96))
        primary.append(f)
    ordered = primary + [f for f in fields if f not in primary]
    data = read(tree, path, TABLE_BYTES)
    require(len(data) >= 4*16384 and len(data)%16384 == 0)
    index = be(data, 3*16384+66, 8)
    root = data[3*16384:4*16384]
    if be(root,24,2) == 18:
        # MariaDB INSTANT can change the physical tails of older records.
        # Only use independently verifiable indexes or the invariant PK.
        try:
            pairs = indexed_text(data,frm,key,fields)
            return path,data,[f.name for f in fields],['username','email'],lambda check: iter(pairs)
        except (ValueError,IndexError,UnicodeError):
            pass
        pk = primary[0]
        require(nkey==1 and (pk.kind in INT_WIDTHS or pk.kind==254))
        offsets = list(root_records(root,3,18,index))
        require(offsets and root[offsets[0]-5]&16)
        def primary_records(check):
            previous = None
            for off in offsets[1:]:
                require(root[off-3]&7 in (0,4))
                if pk.kind == 254:
                    raw = root[off:off+32]
                    require(re.fullmatch(b'[0-9a-f]{32}',raw))
                    value = raw.decode('ascii')
                else:
                    value = mysql_value(pk,root[off:off+INT_WIDTHS[pk.kind]],True)
                require(previous is None or previous < value)
                previous = value
                yield {pk.name:value}
        return path,data,[f.name for f in fields],[pk.name],primary_records
    def page_at(no):
        require(3 <= no < len(data)//16384)
        page = data[no*16384:(no+1)*16384]
        require(be(page,4,4) == no and be(page,24,2) == 0x45bf
                and be(page,66,8) == index and be(page,42,2) & 0x8000)
        return page
    leaf = page_at(3)
    require(leaf[8:16] == b'\xff'*8)
    height = be(leaf,64,2)
    require(height <= 8)
    for level in range(height, 0, -1):
        require(all(f.kind in INT_WIDTHS for f in primary))
        width = sum(INT_WIDTHS[f.kind] for f in primary)
        first = (99 + be(leaf,97,2)) % 16384
        require(120 <= first < 16376-width-4 and leaf[first-3]&7 == 1)
        leaf = page_at(be(leaf,first+width,4))
        require(be(leaf,64,2) == level-1 and be(leaf,8,4) == 0xffffffff)
    readable = []
    for i,f in enumerate(ordered):
        if f.kind not in INT_WIDTHS and f.kind != 15 and not (i<nkey and f.kind==254):
            break
        readable.append(f.name)
    def records(check):
        page = leaf
        seen = set()
        previous = None
        while True:
            check()
            no = be(page,4,4)
            require(no not in seen)
            seen.add(no)
            offset, bound = 99, be(page,40,2)
            require(120 <= bound <= 16376 and be(page,54,2) <= 2048)
            offsets = []
            for _ in range(be(page,54,2)):
                offset = (offset + be(page,offset-2,2)) % 16384
                require(125 <= offset < bound and page[offset-3]&7 == 0)
                offsets.append(offset)
            require((offset + be(page,offset-2,2))%16384 == 112 and len(set(offsets))==len(offsets))
            physical = sorted(offsets)
            ends = dict(zip(physical,physical[1:]+[bound]))
            for offset in offsets:
                if page[offset-5]&32:
                    continue
                decoded = cluster_prefix(page,offset,ends[offset],ordered,nkey)
                if all(f.kind in INT_WIDTHS and business(f.name) for f in primary):
                    pk = tuple(decoded[f.name] for f in primary)
                    require(previous is None or previous < pk)
                    previous = pk
                yield decoded
            nxt = be(page,12,4)
            if nxt == 0xffffffff:
                break
            page = page_at(nxt)
            require(be(page,64,2) == 0 and be(page,8,4) == no)
    return path, data, [f.name for f in fields], readable, records


def dynamic_records(tree, data, state, check=None):
    # Support single blocks or a head and one terminal continuation. A link
    # must point at an actual block boundary and may be consumed only once.
    require(state.options in (1,3) and state.blocks <= 100000)
    heads, tails = [], {}
    pos = blocks = deleted = 0
    while pos < len(data):
        if not blocks%512:
            (check or tree.check)()
        kind = data[pos]
        blocks += 1
        require(blocks <= state.blocks)
        if kind == 0:
            size = be(data,pos+1,3)
            require(size >= 20)
            deleted += 1
            pos += size
        else:
            require(1 <= kind <= 10)
            width = 2 if kind%2 else 3
            start = pos+1+width
            size = be(data,pos+1,width)
            require(0 < size <= MIB)
            pad = 0
            if kind in (3,4,9,10):
                pad = data[start]
                start += 1
            if kind in (5,6):
                chunk = be(data,start,width)
                link = be(data,start+width,8)
                start += width+8
                require(0 < chunk < size)
                heads.append((start,chunk,link,size))
                size = chunk
            elif kind >= 7:
                tails[pos] = start, size
            else:
                heads.append((start,size,None,size))
            pos = start+size+pad
        require(pos <= len(data) and pos%4 == 0)
    require((blocks,deleted,len(heads)) == (state.blocks,state.deleted,state.rows))
    for i,(start,size,link,total) in enumerate(heads):
        if link is not None:
            require(link in tails)
            other,length = tails.pop(link)
            require(size+length == total)
        yield data[start:start+size]+(data[other:other+length] if link is not None else b'')
    require(not tails)


def myisam(tree, t):
    index = t['path']
    base = index[:-4]
    path = base + ('.MYD' if index.endswith('.MYI') else '.myd')
    fields = columns(read(tree, base+'.frm', 128*1024))
    initial = tree.read(index,96)
    state = header(initial,tree.size(index),tree.size(path))
    require(state.length <= 32768 and t.get('rows') in (None,state.rows))
    meta = tree.read(index,state.length)
    require(meta[:96] == initial)
    count, flags = (be(meta,state.base+n,4) for n in (64,68))
    start = state.length - 7*count
    require(count in (len(fields),len(fields)+1) and start >= state.base+100 and 0 <= flags <= 128)
    desc = [(be(meta,i,2),be(meta,i+2,2)) for i in range(start,state.length,7)]
    require(all(w > 0 for _,w in desc))
    if count == len(fields):
        require(not any(f.flags & 0x8000 for f in fields))
        desc.insert(0,(0,0))
    require(desc[0][0] == 0)
    offset = desc[0][1]+1
    selected = set()
    for i,(f,(kind,width)) in enumerate(zip(fields,desc[1:])):
        require(offset == f.offset)
        offset += width
        if business(f.name) and (f.kind == 15 and kind == 8 or INT_WIDTHS.get(f.kind) == width and kind in (0,3)):
            selected.add(i)
    size = be(meta,state.base+44,4)
    require(offset-1 == size)
    data = read(tree,path,TABLE_BYTES)
    require(tree.read(index,96) == initial)
    def records(check):
        if state.options == 0:
            require(flags == 0 and desc[0][1] and len(data)==size*state.blocks and not any(k for k,_ in desc))
            blocks = (data[at:at+size] for at in range(0,len(data),size) if data[at]&1)
        else:
            blocks = dynamic_records(None,data,state,check)
        seen = 0
        for record in blocks:
            seen += 1
            values = _extract(record,desc,flags,selected)
            row = {}
            bit = 1 if state.options == 0 else 0
            for i,f in enumerate(fields):
                missing = False
                if f.flags & 0x8000:
                    require(bit//8 < desc[0][1])
                    missing = record[flags+bit//8] & (1 << (bit%8))
                    bit += 1
                if i in selected:
                    row[f.name] = None if missing else mysql_value(f,values[i],False)
            yield row
        require(seen == state.rows)
    return path, data, [f.name for f in fields], [fields[i].name for i in sorted(selected)], records
