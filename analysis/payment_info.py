"""Aggregate legacy payment ledgers. No SQL execution or recovery of deleted rows."""
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
import posixpath as pp
import re

from myisam import columns, header, little, require
from records import be, innodb
from server_info import BUSINESS, AUDIT, CHINA, add, read_text

MIB = 1024**2
ORDER = ('id', 'pay_memberid', 'pay_orderid', 'pay_amount', 'pay_poundage',
         'pay_actualamount', 'pay_applydate', 'pay_successdate', 'pay_bankcode',
         'pay_notifyurl', 'pay_callbackurl', 'pay_bankname', 'pay_status')
LOG = ('id', 'userid', 'logindatetime', 'loginip', 'loginaddress', 'type')


def _read(tree, path, limit):
    n = tree.size(path)
    require(0 < n <= min(limit, tree.maxfile, tree.limit-tree.bytes))
    data = tree.read(path, n)
    require(len(data) == n)
    return data


def _active(tree, data, state):
    """Support only unfragmented dynamic records. Validate every block boundary."""
    i = active = deleted = 0
    require(state.rows <= 50000 and state.blocks <= 500000)
    require(state.options in (1, 3))
    while i < len(data):
        if not (active + deleted) % 512:
            tree.check()
        kind = data[i]
        if kind == 0:
            length = be(data, i+1, 3)
            require(length >= 20)
            deleted += 1
        else:
            require(kind in (1, 2, 3, 4))
            width = 2 if kind in (1, 3) else 3
            start = i+1+width
            require(start < len(data))
            size = be(data, i+1, width)
            pad = 0
            if kind in (3, 4):
                pad = data[start]
                start += 1
            length = start-i + size + pad
            require(0 < size <= MIB and i+length <= len(data))
            active += 1
            yield data[start:start+size]
        require(length % 4 == 0 and i+length <= len(data))
        i += length
    require((active, deleted, active+deleted) == (state.rows, state.deleted, state.blocks))


def _extract(record, descriptors, flags, indexes):
    """Advance past unrelated fields without interpreting or returning them."""
    pos = flags
    bit = 0
    values = {}
    for i, (kind, width) in enumerate(descriptors):
        size = width
        if kind == 8:  # VARCHAR
            require(pos < len(record))
            size = record[pos]
            pos += 1
            if width > 256 and size == 255:
                size = little(record, pos, 2)
                pos += 2
            require(size <= width-(2 if width > 256 else 1))
        elif kind != 0:
            require(kind in (1, 2, 3, 4) and bit < 8*flags and bit//8 < len(record))
            skip = record[bit//8] & (1 << (bit % 8))
            bit += 1
            if skip:
                size = 0
                if kind in (1,2):  # Space-packed CHAR; large lengths use 7 + 8 bits.
                    require(pos < len(record))
                    size = record[pos]
                    pos += 1
                    if width > 255 and size & 128:
                        require(pos < len(record))
                        size = (size & 127) | (record[pos] << 7)
                        pos += 1
                    require(size < width)
            elif kind == 4:  # BLOB length prefix; do not decode contents
                require(9 <= width <= 12)
                size = width-8 + little(record, pos, width-8)
        require(pos+size <= len(record))
        if i-1 in indexes:
            values[i-1] = record[pos:pos+size] if size or kind in (1,2,8) else bytes(width)
        pos += size
    require(pos == len(record) and (bit+7)//8 == flags)
    return values


def _records(tree, row, layout):
    base = row['path'][:-4]
    index = row['path']
    data_path = next(p for p in tree.files(pp.dirname(base))
                     if p[:-4] == base and p[-4:].lower() == '.myd')
    initial = tree.read(index, 96)
    state = header(initial, tree.size(index), tree.size(data_path))
    require(state.rows == row['rows'] and state.length <= 32768)
    meta = tree.read(index, state.length)
    require(len(meta) == state.length and meta[:96] == initial)
    fields = columns(_read(tree, base+'.frm', 128*1024))
    require(tuple(f.name for f in fields[:len(layout)]) == layout)
    count, flags = (be(meta, state.base+p, 4) for p in (64, 68))
    start = state.length-7*count
    require(count == len(fields)+1 and start >= state.base+100 and 0 < flags <= 128)
    desc = [(be(meta,i,2), be(meta,i+2,2)) for i in range(start,state.length,7)]
    require(desc[0][0] == 0 and all(0 < w <= 65535 for _, w in desc))
    offset = desc[0][1]+1
    for field, (_, width) in zip(fields, desc[1:]):
        require(field.offset == offset)
        offset += width
    require(offset-1 == be(meta, state.base+44, 4))
    if layout == ORDER:
        # NEWDECIMAL(14,4), signed. 10 integer digits in groups of 1+9.
        require(fields[3][1:4] == (246,16,0x402) and desc[4] == (2,7))
        require(fields[12][1:4] == (1,1,10) and desc[13] == (3,1))
        selected = (0,3,12)
    else:
        require(len(fields) == 6 and fields[1].kind == 3 and fields[2].kind == 17)
        require(desc[2:4] == [(3,4),(2,4)])
        selected = (0,1,2)
    require(fields[0].kind == 3 and desc[1] == (3,4))
    data = _read(tree, data_path, 16*MIB)
    seen = set()
    for block in _active(tree, data, state):
        values = _extract(block, desc, flags, selected)
        ident = little(values[0], 0, 4)
        require(ident not in seen)
        seen.add(ident)
        yield values
    require(tree.read(index, 96) == initial)


def _amount(value):
    require(len(value) == 7 and value[0] >= 128)
    high, low, fraction = value[0]-128, be(value,1,4), be(value,5,2)
    require(high < 10 and low < 10**9 and fraction < 10000)
    return Decimal((high*10**9+low)*10000+fraction).scaleb(-4)


def _orders(tree, report, row, source):
    levels = Counter()
    sums = defaultdict(Decimal)
    for values in _records(tree, row, ORDER):
        state = values[12][0]
        require(state in (0,1,2))
        levels[state] += 1
        sums[state] += _amount(values[3])
    basis = '逐块核对 MYD、MYI 和 FRM。仅统计活动记录的 pay_amount，排除删除块。'
    path = row['path'][:-4]+'.MYD'
    for states, caption in (((1,2), '已支付订单'), ((0,), '未支付订单')):
        count = sum(levels[k] for k in states)
        amount = sum(sums[k] for k in states)
        label = 'pay_status = ' + '、'.join(map(str,states))
        money = format(amount, ',.4f')
        if money.endswith('00'):
            money = money[:-2]
        add(report, BUSINESS, caption if source else '订单 · '+label, f'{count} 笔 · {money}',
            path, basis+label+'。'+('分组依据见 '+source if source else '未关联站点源码，按原状态码分组。'), '活动记录')
    row['note'] += ' 已逐块核对全部活动订单与索引记录数。'


def _logins(tree, report, row, source):
    first = {}
    for values in _records(tree, row, LOG):
        uid = little(values[1],0,4)
        stamp = be(values[2],0,4)
        require(0 < uid < 2**32 and 946684800 <= stamp < 2**32)
        first[uid] = min(first.get(uid, stamp), stamp)
    if not first:
        return
    times = []
    for uid, stamp in sorted(first.items(), key=lambda p:p[1])[:40]:
        times.append(f'{uid + (10000 if source else 0)} · {datetime.fromtimestamp(stamp,CHINA):%Y-%m-%d %H:%M:%S}')
    add(report, AUDIT, '按用户编号最早登录' if source else '按 userid 最早登录', '  /  '.join(times),
        row['path'][:-4]+'.MYD', f'逐用户取 logindatetime 最小值，UTC+8。共 {len(first)} 组，最多列出 40 组。'
        + ('用户编号按 userid + 10000 换算，见 '+source if source else '使用原表编号。'), '活动记录', sensitive=True)


def _member_flags(tree, row):
    """One compact root leaf only. Consume length metadata, read one status byte."""
    path = row['path']
    fields = columns(_read(tree, path[:-4]+'.frm',128*1024))
    require(len(fields) >= 22 and fields[0].name == 'id' and fields[0].kind == 3)
    require(fields[1].name == 'username' and fields[21][:4] == ('authorized',1,1,10))
    require(sum(bool(x.flags & 0x8000) for x in fields) == 8)
    page = _read(tree, path, 2*MIB)[49152:65536]
    require(len(page)==16384 and be(page,4,4)==3 and be(page,24,2)==0x45bf)
    require(page[8:16]==b'\xff'*8 and be(page,64,2)==0 and be(page,42,2)&0x8000)
    bound = be(page,40,2)
    require(120 <= bound <= 16376 and be(page,54,2) <= 1024)
    seen = set()
    counts = Counter()
    off = 99
    for _ in range(be(page,54,2)):
        off = (off+be(page,off-2,2)) % 16384
        require(120 <= off < bound and off not in seen and not (page[off-3]&7))
        seen.add(off)
        if page[off-5]&32:
            continue
        require(not page[off-5]&0xc0)
        nulls, bit, ptr = page[off-6], 1, off-7
        pos = off+4+13
        for field in fields[1:21]:
            if field.flags & 0x8000:
                bit <<= 1
                if nulls & (bit>>1):
                    continue
            if field.kind == 15:
                require(ptr >= 120)
                length = page[ptr]
                ptr -= 1
                if field.width > 255 and length & 128:
                    require(not length&64 and ptr >= 120)
                    length = ((length&63)<<8)+page[ptr]
                    ptr -= 1
                require(length <= field.width)
            elif field.kind == 246:
                require(field.width == 16 and field.flags == 0x402)
                length = 7
            else:
                require(field.kind in (1,3))
                length = 1 if field.kind == 1 else 4
            pos += length
        require(pos < bound and page[pos] in (0,1,2))
        counts[page[pos]] += 1
    require((off+be(page,off-2,2))%16384==112 and sum(counts.values())==row['rows'])
    return counts


def _semantics(tree, report):
    """Only attach labels supported by a unique matching application."""
    if tree.scope != '/':
        return {}
    matches = []
    for root in {s.get('root','') for s in report.get('sites',[])[:24]}:
        if not root.startswith(('/www/wwwroot/','/var/www/','/srv/','/opt/')):
            continue
        base = root+'/Application/Admin/Controller/'
        index = base+'IndexController.class.php'
        if not tree.exists(index):
            continue
        compact = lambda path: re.sub(r'\s+', '', read_text(tree,path,256*1024)).replace('"',"'")
        code = compact(index)
        if "M('Order')->where(['pay_status'=>['in','1,2']])->sum('pay_amount')" not in code:
            continue
        info = {}
        stat = base+'StatisticsController.class.php'
        stats = compact(stat)
        if "['O.pay_status']=0;" in stats and 'pay_amount' in stats:
            info['order'] = index+'、'+stat
        user = base+'UserController.class.php'
        users = compact(user)
        if "switch($item['authorized']){case1:" in users and "='已认证'" in users:
            info['member'] = user
        if "['userid']+=10000;" in users and "M('Loginrecord')" in users:
            info['loginrecord'] = user
        matches.append(info)
    return matches[0] if len(matches)==1 else {}


def collect(tree, report):
    packs = report.get('databases',[])
    candidates = []
    for pack in packs:
        if pack['engine'] != 'MyISAM':
            continue
        for row in pack['tables']:
            if tuple(row['cols'][:len(ORDER)]) == ORDER and row['name'].endswith('_order'):
                candidates.append((pack,row['name'][:-5]))
    if not candidates:
        return
    sources = _semantics(tree, report) if len(candidates)==1 else {}
    budget = [24*MIB]
    for pack, prefix in candidates[:4]:
        rows = {t['name'][len(prefix):]:t for t in pack['tables'] if t['name'].startswith(prefix)}
        for name, fn in [('order',_orders), ('loginrecord',_logins)]:
            row = rows.get(name)
            if not row or row['rows'] is None:
                continue
            try:
                fn(tree,report,row,sources.get(name))
            except (ValueError, OSError, StopIteration, IndexError, OverflowError):
                row['note'] += ' 结构或读取范围不足，未计算业务汇总。'
        for group in packs:
            if group['engine'] != 'InnoDB' or group['path'] != pack['path']:
                continue
            for row in group['tables']:
                name = row['name'].removeprefix(prefix)
                if not row['name'].startswith(prefix) or name not in ('member','moneychange','channel'):
                    continue
                try:
                    if row['rows'] is None:
                        size = tree.size(row['path'])
                        if size+128*1024 > tree.limit-tree.bytes:
                            continue
                        row.update(innodb(tree,row['path'],budget))
                    if row['rows'] is None:
                        continue
                    rows[name] = row
                    if name == 'member':
                        flags = _member_flags(tree,row)
                        source = sources.get(name)
                        add(report,BUSINESS,'已认证用户' if source else '用户 · authorized = 1',
                            f"{flags[1]} / {row['rows']} 人",row['path'],
                            '按活动记录中的 authorized 字段计数。'+('状态 1 的定义见 '+source if source else '未关联站点源码。'),'物理页统计')
                except (ValueError, OSError, IndexError):
                    continue
        for name, label, cols in [('member','用户表',{'id','username','authorized'}),
                                  ('channel','供应商通道',{'id','code','title','paytype'}),
                                  ('moneychange','资金流水',{'userid','money','datetime','ymoney','gmoney'}),
                                  ('sms_template','短信模板表',{'template_code','template_content'})]:
            row = rows.get(name)
            if row and row['rows'] is not None and cols.issubset(row['cols']):
                add(report,BUSINESS,label,row['name']+' · '+str(row['rows'])+' 条',row['path'],
                    '根据表名和字段组合识别。'+row['note'],'文件统计')
