"""Read-only data summaries. Never execute a dump or display account/secret values."""
import collections, gzip, re, sqlite3, struct, json, zlib
from datetime import datetime, timezone
from pathlib import PurePosixPath
from time import monotonic
import posixpath as pp

def table(name,cols=(),rows=None,path='',note='',preview=()):
    return dict(name=name,cols=list(cols),rows=rows,path=path,note=note,preview=list(preview))

def db(kind,name,path,tables,note):
    return dict(engine=kind,name=name,path=path,tables=tables,note=note)

ID=re.compile(r'[\w$#.\-]{1,120}\Z',re.UNICODE)
def clean_numeric(k,x):
    if x is None:return '—'
    s=str(x)[:55]
    if k in ('created_at','started_at','completed_at','at','addtime','login_time','create_time','update_time','shipped_at','date','timestamp','smstime'):
        if re.fullmatch(r'[12]\d{9}(?:\d{3})?',s):
            try:return datetime.fromtimestamp(int(s[:10]),timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
            except Exception:return '—'
        if re.fullmatch(r'\d{4}-\d\d-\d\d[ T0-9Z.+:-]{0,38}',s):return s
    if k in ('status','completed','count','qty','quantity','amount','price','bytes','bytes_sent','filesize','type','is_top','is_display','is_login','is_reg','size','orders'):
        if re.fullmatch(r'-?\d{1,16}(?:\.\d{1,6})?',s):return s
        if s.lower() in ('success','failed','error','done','completed','running','pending','cancelled','enabled','disabled','ok','true','false'):return s
    if k=='method' and s in ('GET','HEAD','POST','PUT','DELETE','OPTIONS'):return s
    if k=='kind' and re.fullmatch(r'[a-z_]{3,28}',s):return s
    if k in ('fileext','extension') and re.fullmatch(r'[a-zA-Z]{2,5}',s):return s
    return None
SAMPLE=set('created_at started_at completed_at at addtime login_time create_time update_time shipped_at date timestamp smstime status completed count qty quantity amount price bytes bytes_sent filesize type is_top is_display is_login is_reg size orders method kind fileext extension'.split())
def sqlite_summary(tree,path):
    if tree.size(path)>96*1024**2:raise ValueError('large sqlite')
    con=sqlite3.connect(':memory:')
    ticks=0
    def halt():
        nonlocal ticks
        ticks+=1
        return int(ticks>10000)
    try:
        data=tree.read(path,96*1024**2)
        if data[:16]!=b'SQLite format 3\x00':raise ValueError('not sqlite')
        # A detached in-memory copy reads only the committed main file; never attach a WAL.
        if data[18:20]==b'\x02\x02': data=data[:18]+b'\x01\x01'+data[20:]
        con.deserialize(data)
        con.execute('pragma trusted_schema=OFF')
        con.execute('pragma query_only=ON')
        con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,4*1024**2)
        con.set_progress_handler(halt,2000)
        tables=[]
        for (name,) in con.execute("select name from sqlite_schema where type='table' and sql like 'CREATE TABLE%' and name not like 'sqlite_%' order by name limit 500").fetchall():
            if not ID.fullmatch(name):continue
            q='"'+name+'"'
            cols=[x[1] for x in con.execute('SELECT * FROM pragma_table_info(?)',(name,)) if ID.fullmatch(x[1])]
            entry=table(name,cols)
            tables.append(entry)
            try:
                entry['rows']=con.execute('select count(*) from '+q).fetchone()[0]
                show=[c for c in cols if c in SAMPLE][:6]
                if re.search(r'(?i)(credential|secret|session|password|token|^users?$|config|auth|keyring)',name):continue
                if show:
                    fields=','.join('"'+c+'"' for c in show)
                    for vals in con.execute('select '+fields+' from '+q+' limit 12'):
                        row={k:v for k,x in zip(show,vals) if (v:=clean_numeric(k,x))}
                        if row:entry['preview'].append(row)
                if 'completed' in cols:
                    n=con.execute('select count(*) from '+q+' where completed=1').fetchone()[0]
                    entry['note']=f'完成标记为 1 的记录共 {n} 条'
                elif 'status' in cols:
                    arr=con.execute('select status,count(*) from '+q+' group by status order by count(*) desc limit 6')
                    entry['note']=' · '.join(f'{v} × {n}' for a,n in arr if (v:=clean_numeric('status',a)))
            except sqlite3.Error:entry['note']='未能完整读取此表'
        return db('SQLite',pp.basename(path),path,tables,'只读主文件快照，未合并 WAL。可按表读取业务记录。')
    finally:con.close()

# Tokenize quoted strings before row boundaries, including escaped SQL quotes.
SINGLE=rb"'(?:[^'\\]++|\\.|'')*+'"
DOUBLE=rb'"(?:[^"\\]++|\\.|"")*+"'
TUPLE=re.compile(rb'\(((?:[^()\'"]++|'+SINGLE+b'|'+DOUBLE+rb')*+)\)',re.S)
FIELD=re.compile(rb"(?:^|,)("+SINGLE+b"|"+DOUBLE+rb"|[^,]*)")
CREATE=re.compile(rb'CREATE\s+TABLE\s+(?:IF NOT EXISTS\s+)?[\x60"\[]?([^\s\x60"(\]]+)',re.I)
INSERT=re.compile(rb'(?:INSERT(?:\s+IGNORE)?\s+INTO|REPLACE\s+INTO)\s+[\x60"]?([^\s\x60"(]+)[\x60"]?\s*(?:\(([^)]*)\))?\s*VALUES\s*',re.I)
def sql_summary(tree,path):
    tables={}
    current=None
    total=0
    incomplete=False
    def get(name):
        label=name.decode('utf8','replace')[:128]
        return tables.setdefault(label,table(label,rows=0))
    with tree.open(path) as inp:
        stream=gzip.GzipFile(fileobj=inp) if path.lower().endswith('.gz') else inp
        while True:
            line=stream.readline(16*1024**2)
            if not line:break
            total+=len(line)
            if len(line)>=16*1024**2 or total>512*1024**2 or len(tables)>1500:
                incomplete=True;break
            line=line.strip()
            if not line or line.startswith((b'--',b'/*',b'#')):continue
            line=line.rstrip()
            m=CREATE.match(line)
            if m:
                current=get(m[1])
                line=line[m.end():].lstrip(b' (')
            m=INSERT.match(line)
            if m:
                current=None
                t=get(m[1])
                vals=line[m.end():]
                while not vals.endswith(b';') and len(vals)<16*1024**2:
                    more=stream.readline(16*1024**2)
                    if not more:break
                    total+=len(more)
                    vals+=more.rstrip()
                cols=t['cols'] if not m[2] else [x.strip(' "\x60') for x in m[2].decode('utf8','replace').split(',')]
                show=[(j,k) for j,k in enumerate(cols) if k in SAMPLE]
                safe=not re.search(r'(?i)(admin$|credential|secret|session|password|token|config|keyring)',t['name'])
                count=0
                last=0
                for row in TUPLE.finditer(vals):
                    if vals[last:row.start()].strip(b' \r\n\t,'):incomplete=True
                    last=row.end()
                    count+=1
                    if show and safe and len(t['preview'])<6 and count<15:
                        chunk=row.group(1)
                        if len(chunk)>30000:continue
                        fields=[a[1].strip().strip(b"'\x22") for a in FIELD.finditer(chunk)]
                        preview={k:v for j,k in show if j<len(fields) and (v:=clean_numeric(k,fields[j][:60].decode('ascii','replace')))}
                        if preview:t['preview'].append(preview)
                if not count or vals[last:].strip(b' \n\r\t;'):incomplete=True
                t['rows']+=count
                continue
            if current is not None:
                for col in re.findall(rb'(?:^|,)\s*[\x60"]?([\w\x80-\xff]+)[\x60"]?\s+[a-zA-Z]+',line):
                    txt=col.decode('utf8','replace')
                    if txt.upper() not in ('PRIMARY','FOREIGN','KEY','UNIQUE','INDEX','CONSTRAINT','CHECK','FULLTEXT'):
                        current['cols'].append(txt)
                if line.endswith(b';'):current=None
    note='按 SQL 中的 INSERT / REPLACE 元组统计，未执行 SQL。备份时点可能与表空间不同。'
    if incomplete:
        note='部分语句超限或不受支持，仅显示已识别的元组。'+note
        for t in tables.values():
            if t['rows']==0:
                t['countUnknown']=True
    return db('SQL 备份',pp.basename(path),path,list(tables.values()),note)

def be(b,at,n):
    return int.from_bytes(b[at:at+n],'big')

def sdi(data):
    for p in re.finditer(b'\x78[\x01\x5e\x9c\xda]',data):
        try:
            raw=zlib.decompressobj().decompress(data[p.start():],1024*1024)
            if not raw.startswith(b'{'):continue
            obj=json.loads(raw)
            if obj.get('dd_object_type')!='Table':continue
            cols=[n['name'] for n in obj['dd_object']['columns'] if n.get('hidden',1)==1 and ID.fullmatch(n.get('name',''))]
            v=int(obj['mysqld_version_id'])
            return cols,f'SDI · MySQL {v//10000}.{v//100%100}.{v%100}'
        except (ValueError, KeyError, TypeError,zlib.error):continue
    return [],''
def innodb_name(path):
    def decode(match):
        c=chr(int(match[1],16))
        return c if c.isprintable() else match[0]
    return re.sub(r'@([0-9A-Fa-f]{4})',decode,pp.basename(path)[:-4])

def innodb(tree,path,budget):
    name=innodb_name(path)
    cols=[];meta=''
    frm=path[:-4]+'.frm'
    if getattr(tree,'allowed',lambda p: True)(frm) and tree.exists(frm):
        from myisam import columns
        raw=tree.read(frm,128*1024)
        try:
            cols=[f.name for f in columns(raw,extended=True)]
            meta='FRM 字段目录'
        except (ValueError,IndexError):
            fields=re.findall(rb'\xff(?:[\w\x80-\xff]{1,64}\xff)+',raw)
            if fields:
                cols=[v.decode('utf8','replace') for v in max(fields,key=lambda x:x.count(b'\xff')).split(b'\xff') if v]
                meta='FRM 字段候选'
    size=tree.size(path)
    t=table(name,cols,path=path)
    if size>budget[0] or size>min(getattr(tree,'maxfile',256*1024**2),256*1024**2) or size%16384:
        t['note']='未统计，表空间过大或页格式不适用'; return t
    budget[0]-=size
    idx=None;rows=leaves=0; bad=False; root_leaf=False
    with tree.open(path) as fp:
        for pos in range(size//16384):
            page=fp.read(16384)
            if len(page)<16384:bad=True;break
            typ=be(page,24,2)
            if typ==0x45bd and not cols:
                cols,meta=sdi(page)
                t['cols']=cols
            if typ!=0x45bf or be(page,4,4)!=pos:continue
            if idx is None:
                idx=be(page,66,8)
                # A compact file-per-table B-tree can shrink to its root.
                # Freed pages can still contain well-formed rows and the same ID.
                root_leaf=pos==3 and be(page,64,2)==0
                if root_leaf and page[8:16]!=b'\xff'*8:bad=True
            elif root_leaf:continue
            if be(page,66,8)!=idx or be(page,64,2)!=0:continue
            if not be(page,42,2)&0x8000:bad=True;continue
            leaves+=1
            # Compact record list. Ignore delete-marked rows, never read field payloads.
            offset=99; total=be(page,54,2)
            for j in range(total+1):
                offset=(offset+be(page,offset-2,2))%16384
                if offset==112:
                    if j!=total:bad=True
                    break
                if offset<120 or offset>=16376:
                    bad=True;break
                if not page[offset-5]&32:rows+=1
            else:bad=True
    if leaves and not bad:t['rows']=rows
    t['note']=' · '.join(filter(None,[meta, ('聚簇索引根页即唯一叶页，已排除残留页' if root_leaf else f'{leaves} 个聚簇索引叶页') if leaves and not bad else '页格式未确认']))
    return t


def pg_records(fh,limit,*,headers_only=False,with_header=False):
    # PostgreSQL 14 x86-64, standard 8 KiB heap pages. No transaction log replay.
    for _ in range(limit):
        page=fh.read(8192)
        if not page:break
        if len(page)!=8192:raise ValueError('truncated heap')
        if not any(page[:24]):continue
        low,high,special,version=struct.unpack_from('<HHHH',page,12)
        if not (24<=low<=high<=special<=8192 and version==8196):raise ValueError('page layout')
        for offset in range(24,low,4):
            lp=struct.unpack_from('<I',page,offset)[0]
            if lp>>15&3!=1:continue
            pos,n=lp&32767,lp>>17
            if pos<high or pos+n>special or n<23:continue
            xmax=struct.unpack_from('<I',page,pos+4)[0]
            flags=struct.unpack_from('<H',page,pos+20)[0]
            if flags & 0x0300==0x0200 or (xmax and not flags & 0x0880):continue
            if with_header:
                yield page[pos:pos+n]
            else:
                yield None if headers_only else page[pos+page[pos+22]:pos+n]
def pg_name(data):
    name=data[4:68].partition(b'\0')[0].decode('utf8','replace')
    return name if ID.fullmatch(name) else ''
def pg_summary(tree,folder,*,version=None,metadata_only=False,budget=None,count_until=None):
    """Read names from the catalog first. Only a deep scan opens heap files."""
    system={1,4,5}
    base=folder+'/base'
    if not tree.isdir(base):return []
    if version is None:version=tree.text(folder+'/PG_VERSION',32).strip()
    if not re.fullmatch(r'\d{1,2}(?:\.\d)?',version):return []
    def catalog(path,pages):
        if not tree.exists(path) or tree.isdir(path):raise FileNotFoundError()
        size=tree.size(path)
        if size%8192:raise ValueError('truncated catalog')
        if size>8192*pages or budget is not None and size>budget[0]:
            raise OverflowError('catalog budget')
        if budget is not None:budget[0]-=size
        # Scan a large pg_class as a bounded stream of pages. This uses the
        # same 128 KiB read accounting as a JAR, not a large file download.
        stream=tree.archive if metadata_only and size>getattr(tree,'maxfile',size) else tree.open
        with stream(path) as f:
            yield from pg_records(f,size//8192)
            if f.tell()!=size:raise ValueError('truncated catalog')

    out=[]
    roots=[d for d in tree.dirs(base) if re.fullmatch(r'[0-9]{1,10}',pp.basename(d))
           and int(pp.basename(d)) not in system]
    # Process normal database OIDs before initdb's remaining template catalogs.
    roots.sort(key=lambda d:(int(pp.basename(d))<16384,int(pp.basename(d))))
    for root in roots[:32]:
        oid=pp.basename(root)
        label='PostgreSQL '+version
        prefix='OID '+oid
        if version!='14':
            out.append(db(label,prefix,root,[],'已识别数据目录。物理表目录解析仅支持 PostgreSQL 14 标准堆页。'))
            continue
        ns={};entries={};notes=[]
        try:
            if tree.exists(root+'/2615'):
                for rec in catalog(root+'/2615',64):
                    if len(rec)>=68:ns[struct.unpack_from('<I',rec)[0]]=pg_name(rec)
        except (ValueError,OSError,OverflowError):
            notes.append('命名空间目录不可用。')
        try:
            for rec in catalog(root+'/1259',4096):
                if len(rec)<118 or rec[115]!=114:continue
                space=struct.unpack_from('<I',rec,68)[0]
                if space!=2200 and (space<16384 or ns.get(space,'').startswith('pg_')):continue
                name=pg_name(rec)
                if not name:continue
                rel=struct.unpack_from('<I',rec)[0]
                file_no=struct.unpack_from('<I',rec,88)[0]
                if not file_no:continue
                if space!=2200:name=ns.get(space,'schema_'+str(space))+'.'+name
                oidpath=root+'/'+str(file_no)
                if len(entries)>=4096:
                    notes.append('仅列出前 4,096 张表。')
                    break
                entries[rel]=table(name,path=oidpath)
        except OverflowError:
            out.append(db(label,prefix,root,[],'系统表目录超过本次读取范围，可单独深入分析数据目录。'))
            continue
        except (ValueError,OSError):
            out.append(db(label,prefix,root,[],'无法读取 pg_class，或系统表目录页格式不适用。'))
            continue
        if not entries:continue
        if not metadata_only:
            try:
                for rec in catalog(root+'/1249',6000):
                    if len(rec)<82:continue
                    rel=struct.unpack_from('<I',rec)[0]
                    if rel in entries and struct.unpack_from('<h',rec,78)[0]>0:
                        col=pg_name(rec)
                        if col and not col.startswith('........') and col not in entries[rel]['cols']:
                            entries[rel]['cols'].append(col)
            except (ValueError,OSError,OverflowError):
                notes.append('字段目录不可用或超出本次读取范围，字段可能不完整。')
        prioritized=['projects','users','namespaces','issues','merge_requests','notes','project_statistics','events','ci_pipelines','snippets','repositories','groups','audit_events']
        ordered=sorted(entries.values(),key=lambda t:(prioritized.index(t['name']) if t['name'] in prioritized else 99,t['name']))
        if metadata_only:
            # Zero-byte heaps are empty without reading a single application page.
            if hasattr(tree,'empty_heaps'):
                empty=tree.empty_heaps(root,{pp.basename(t['path']) for t in ordered})
                for t in ordered:
                    if pp.basename(t['path']) in empty:
                        t['rows']=0
            notes.append('快速分析按 pg_class 列出普通表，标识长度为零的堆文件。深入分析可核对字段和物理页记录数。')
            out.append(db(label,prefix,root,ordered,''.join(notes)))
            continue
        remaining=64*1024**2 if budget is None else min(budget[0],64*1024**2)
        for t in ordered:
            if (remaining<=0 or getattr(tree,'requests',0)>=14000
                    or count_until is not None and monotonic()>=count_until):
                notes.append('已达到本次物理页统计上限，仅列出其余表的结构。')
                break
            try:
                if not tree.exists(t['path']) or tree.isdir(t['path']):raise FileNotFoundError()
                n=tree.size(t['path'])
                if n==0 and not tree.exists(t['path']+'.1'):t['rows']=0;continue
                if n%8192:raise ValueError('truncated heap')
                if n>remaining or n>16*1024**2 or tree.exists(t['path']+'.1'):
                    t['note']='表文件超出本次统计范围';continue
                remaining-=n
                if budget is not None:budget[0]-=n
                with tree.open(t['path']) as f:
                    count=sum(1 for _ in pg_records(f,n//8192,headers_only=True))
                    if f.tell()!=n:raise ValueError('truncated heap')
                    t['rows']=count
            except (OSError,ValueError):t['note']='表文件无法读取或页格式不适用'
        notes.append('按 PostgreSQL 系统目录识别普通表，按堆页元组标志估算，未重放 WAL 或验证事务快照。')
        out.append(db(label,prefix,root,ordered,''.join(notes)))
    if len(roots)>32 and out:out[0]['note']+='仅检查前 32 个数据库目录。'
    return sorted(out,key=lambda d:not d['tables'])

