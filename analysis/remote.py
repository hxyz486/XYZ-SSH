"""Bounded, read-only analysis of an authenticated SSH session's project files."""
import hashlib, io, stat, time, threading, re, posixpath as pp
from datetime import datetime, timezone
from contextlib import suppress, contextmanager
from functools import lru_cache
from engine import Reader, clean, progress, progress_sink
from records import db, table, innodb, innodb_name, pg_summary
from site_inspect import inspect_sites
from viewer.viewer_export import enrich_tree
from case_review import checks
from server_info import system_info, service_info, finish_info
from container_info import enrich_containers, scoped_containers
from pve_info import inspect_pve
from deployment_info import collect as deployment_info
from payment_info import collect as payment_info
from account_events import collect as account_events

MIB=1024**2
class Halt(BaseException):
    """Must pass through best-effort per-file parsers."""
class Cancelled(Halt): pass

class ArchiveReader(io.RawIOBase):
    """Seek the directory at the end of an archive, cache nearby class data."""
    def __init__(self,tree,stream,size):
        super().__init__()
        self.tree=tree;self.stream=stream;self.size=size;self.offset=0
        self.block=lru_cache(maxsize=6)(self._read)
    def seekable(self):return True
    def readable(self):return True
    def tell(self):return self.offset
    def seek(self,pos,whence=0):
        at=(0,self.offset,self.size)[whence]+pos
        if at<0:raise OSError('bad position')
        self.offset=at
        return at
    def _read(self,idx):
        t=self.tree;t.check()
        start=idx*131072
        n=min(131072,self.size-start)
        if n<1:return b''
        if t.bytes+n>t.limit:raise Halt('已达到本次读取上限。可单独分析该归档。')
        t.requests+=1
        self.stream.seek(start)
        data=self.stream.read(n)
        t.bytes+=len(data)
        if len(data)!=n:raise OSError('truncated archive')
        return data
    def read(self,n=-1):
        self.tree.check()
        left=self.size-self.offset
        n=min(n,left) if n>=0 else left
        if n>8*MIB:raise ValueError('archive directory too large')
        chunks=[]
        while n>0:
            block,inside=divmod(self.offset,131072)
            part=self.block(block)[inside:inside+n]
            chunks.append(part);n-=len(part);self.offset+=len(part)
        return b''.join(chunks)

def normal_path(p):
    if not isinstance(p,str) or len(p)>1024 or not p.startswith('/') or re.search(r'[\x00-\x1f\\]',p) or '..' in p.split('/'):
        raise ValueError('请输入绝对项目路径')
    return '/'+pp.normpath(p).lstrip('/')

class SftpTree:
    def __init__(self,sftp,stop,deep,scope='/'):
        self.sftp=sftp
        self.deep=deep
        self.stop=stop
        self.scope=normal_path(scope)
        self.deadline=time.monotonic()+(240 if deep else 55)
        self.limit=(192 if deep else 10)*MIB
        self.maxdirs=900 if deep else 125
        self.maxfile=(96 if deep else 2)*MIB
        self.bytes=self.requests=self.dirs_read=self.errors=0
        self.issues=set()
        self.info={}
        self.unit_links={}
        self.file_hashes={}
        self.list=lru_cache(maxsize=900)(self._list)
        self.sftp.get_channel().settimeout(14)
    def check(self):
        if self.stop.is_set():raise Cancelled()
        if time.monotonic()>self.deadline:raise Halt('达到时间上限，保留已完成的分析。')
        if self.requests>16000:raise Halt('达到请求上限。可在文件面板选择较小的项目目录。')
    def node(self,p):
        self.check()
        p=normal_path(p)
        # Check each prefix once. Never follow a symlink out of the chosen tree.
        if p=='/':return None
        if p not in self.info:
            parent=pp.dirname(p)
            if parent!='/' and not self.isdir(parent):return None
            self.requests+=1
            try:
                a=self.sftp.lstat(p)
                self.info[p]=a if stat.S_ISREG(a.st_mode) or stat.S_ISDIR(a.st_mode) else None
            except OSError as e:
                if e.errno!=2:self.fail(p)
                self.info[p]=None
        return self.info[p]
    def allowed(self,p):
        return self.scope=='/' or p==self.scope or p.startswith(self.scope+'/')
    def link_target(self,p):
        """Inspect one link's text only. Never open the link or its target."""
        p=normal_path(p)
        if not self.allowed(p) or not self.isdir(pp.dirname(p)):return ''
        self.check()
        try:
            self.requests+=1
            if not stat.S_ISLNK(self.sftp.lstat(p).st_mode):return ''
            self.requests+=1
            target=self.sftp.readlink(p)
            dest=normal_path(pp.normpath(pp.join(pp.dirname(p),target)))
            return dest if self.allowed(dest) else ''
        except (OSError, TypeError, ValueError, AttributeError):return ''
    def fail(self,p):
        self.errors+=1
        if len(self.issues)<4:self.issues.add(clean(p,100))
    def empty_heaps(self,root,names):
        """Optional metadata pass. Never discard the catalog for a large directory."""
        if not self.allowed(root) or not self.isdir(root) or self.dirs_read>=self.maxdirs:
            return set()
        self.requests+=1
        self.dirs_read+=1
        empty,segmented=set(),set()
        until=min(self.deadline-5,time.monotonic()+10)
        try:
            for n,item in enumerate(self.sftp.listdir_iter(root,read_aheads=4)):
                if self.stop.is_set():raise Cancelled()
                if n>=32768 or time.monotonic()>until:
                    return set()
                name=item.filename
                if name in names and stat.S_ISREG(item.st_mode or 0) and item.st_size==0:
                    empty.add(name)
                elif name and name.endswith('.1'):
                    segmented.add(name[:-2])
        except (OSError,UnicodeError,AttributeError):
            self.fail(root)
            return set()
        return empty-segmented
    def _list(self,p):
        self.check()
        if not self.allowed(p) or not self.isdir(p):return {}
        out={}
        if self.dirs_read>=self.maxdirs:raise Halt('已达到目录上限。可对目标项目单独分析。')
        self.dirs_read+=1
        self.requests+=1
        unit_dir=re.fullmatch(r'/etc/systemd/system/[^/]+\.(wants|requires)',p)
        if unit_dir:self.unit_links[p]=set()
        try:
            for a in self.sftp.listdir_iter(p,read_aheads=4):
                self.check()
                n=a.filename
                if not n or n in ('.','..') or re.search(r'[/\\\x00-\x1f]',n): continue
                if unit_dir and n.endswith('.service') and stat.S_ISLNK(a.st_mode or 0):
                    if len(self.unit_links[p])>=7500:raise Halt('服务链接过多，已保留部分结果。')
                    self.unit_links[p].add(n)
                if a.st_mode is None or not (stat.S_ISREG(a.st_mode) or stat.S_ISDIR(a.st_mode)):continue
                out[n]=a
                self.info[pp.join(p,n)]=a
                if len(out)>=7500 or len(self.info)>=70000:raise Halt('目录项过多。请单独选择子目录。')
        except (OSError,UnicodeError):
            self.fail(p)
        return out
    def dirs(self,p):
        for n,a in self.list(p).items():
            if stat.S_ISDIR(a.st_mode):yield pp.join(p,n)
    def files(self,p):
        for n,a in self.list(p).items():
            if stat.S_ISREG(a.st_mode):yield pp.join(p,n)
    def exists(self,p):return self.node(p) is not None if p!='/' else True
    def isdir(self,p):
        if p=='/':return True
        a=self.node(p)
        return bool(a and stat.S_ISDIR(a.st_mode))
    def size(self,p):
        a=self.node(p)
        if a is None:raise FileNotFoundError()
        return a.st_size or 0
    def read(self,p,size=2*MIB):
        p=normal_path(p)
        a=self.node(p)
        if not self.allowed(p) or a is None or not stat.S_ISREG(a.st_mode):raise PermissionError()
        length=min(size,a.st_size or 0)
        if length>self.maxfile:raise ValueError('文件超过本次读取上限')
        if self.bytes+length>self.limit:raise Halt('已达到读取上限，保留部分结果。可缩小目录范围重试。')
        self.requests+=1
        data=bytearray()
        with self.sftp.open(p,'rb') as f:
            if length>256*1024 and hasattr(f,'prefetch'):
                f.prefetch(length,max_concurrent_requests=12)
            while len(data)<length:
                self.check()
                chunk=f.read(min(128*1024,length-len(data)))
                if not chunk:break
                self.bytes+=len(chunk)
                data+=chunk
        if len(data)==a.st_size and p.lower().endswith(('.db','.db3','.sqlite','.sqlite3','.sql','.sql.gz','.ibd','.myi','.myd','.frm')):
            self.file_hashes[p]=hashlib.sha256(data).hexdigest()
        return bytes(data)
    def open(self,p):return io.BytesIO(self.read(p,self.size(p)))
    @contextmanager
    def archive(self,p):
        if not self.allowed(normal_path(p)) or self.isdir(p):raise PermissionError()
        size=self.size(p)
        with self.sftp.open(p,'rb') as fp:
            reader=ArchiveReader(self,fp,size)
            try:yield reader
            finally:reader.block.cache_clear()
    def text(self,p,size=2*MIB):return self.read(p,size).decode('utf-8-sig','replace')

class RemoteReader(Reader):
    def __init__(self,tree,label,deep):
        self.t=tree;self.deep=deep;self.label=label;self.scoped=tree.scope!='/'
        self.r=dict(format='XYZ-SSH/3',name=label,root=tree.scope,mode='deep' if deep else 'quick',
                    timestamp=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                    items=[],databases=[],questions=[],basicInfo=[],containers=[],warnings=[],checked=0,sites=[])
        self.visited=set();self.db_seen=set();self.extra=set();self.seen=set()
        self.budget=[(128 if deep else 2)*MIB];self.maxtext=18*MIB if deep else MIB;self.limited=False
        self.pg_budget=[(128 if deep and self.scoped else 32 if deep else 3)*MIB]
        self.roots=[]
        self.quick_code=0
        self.quick_databases=0
        self.steps=[]
        self.phase_start=time.monotonic()
        self.phase_name=None
        self.baseline=(0,0,0,0,0)
    def phase(self,name=None):
        t=self.t
        now=time.monotonic()
        counters=(t.bytes,t.dirs_read,t.requests,t.errors,len(self.r['warnings']))
        if self.phase_name:
            size,dirs,requests,errors,warnings=(x-y for x,y in zip(counters,self.baseline))
            self.steps.append(dict(name=self.phase_name,readBytes=size,folders=dirs,
                requests=requests,errors=errors,warnings=warnings,elapsed=round(now-self.phase_start,3)))
        self.phase_name=name
        self.baseline=counters
        self.phase_start=now
        if name:progress(name)
    def database_folder(self,p):
        if p in self.db_seen:return
        if not self.scoped and pp.basename(p) in ('mysql','sys','performance_schema','information_schema'):
            self.db_seen.add(p)
            return
        if 'PG_VERSION' in self.t.list(p):
            self.db_seen.add(p)
            return self.postgres_folder(p)
        if self.deep and self.scoped:
            return super().database_folder(p)
        self.db_seen.add(p)
        self.myisam_folder(p)
        files=sorted(f for f in self.t.files(p) if f.lower().endswith('.ibd')
                     and pp.basename(f).lower() not in ('mysql.ibd','sys.ibd'))[:320]
        if files:self.add_db(db('InnoDB',pp.basename(p),p,[table(innodb_name(x),path=x) for x in files],
                                '按表空间文件列出。运行中的数据库请通过「连接数据库」核对结构和记录。'))
    def postgres_folder(self,p):
        t=self.t
        v='';sources=[]
        note='未确认普通表。请检查 base 目录、读取权限和物理页格式。'
        try:
            raw=t.text(p+'/PG_VERSION',32).strip()
            if re.fullmatch(r'\d{1,2}(?:\.\d)?',raw):v=raw
            if v=='14':
                progress('读取 PostgreSQL 物理目录' if self.deep else '读取 PostgreSQL 表名')
                # Keep capacity for logs, applications and other databases.
                reserve=0 if self.scoped else min(t.limit//4,(8 if self.deep else 2)*MIB)
                self.pg_budget[0]=min(self.pg_budget[0],max(0,t.limit-t.bytes-reserve))
                # A high-latency connection may require one round trip per table.
                # Return schemas before this stage can consume the whole deadline.
                sources=pg_summary(t,p,version=v,metadata_only=not self.deep,budget=self.pg_budget,
                                   count_until=t.deadline-(15 if self.scoped else 120))
            else:note='物理表目录解析仅支持 PostgreSQL 14 标准堆页。可使用只读连接核对。'
        except (OSError,ValueError):
            note='未能读取 PostgreSQL 数据目录，请核对权限与物理页格式。'
        self.hint('组件','PostgreSQL',v or '物理目录',p,'按数据目录版本确认。')
        for source in sources or [db(('PostgreSQL '+v).strip(),'数据目录',p,[],note)]:
            self.add_db(source)
    def complete_innodb(self):
        """Use the remaining whole-host budget after the application-specific checks."""
        t=self.t
        for source in self.r['databases']:
            if source['engine']!='InnoDB':continue
            progress('核对 InnoDB 表空间 · '+clean(source['name'],80))
            for row in source['tables']:
                # Reuse counts already produced by the business parsers.
                if row['rows'] is not None:continue
                available=t.limit-t.bytes-2*MIB
                if available<100000 or t.requests>=14500:break
                self.budget[0]=min(self.budget[0],available-100000)
                try:row.update(innodb(t,row['path'],self.budget))
                except (OSError,ValueError):row['note']='无法读取表空间或字段文件。'
            n=sum(row['rows'] is not None for row in source['tables'])
            source['note']=(f"{n} / {len(source['tables'])} 张表按聚簇索引统计，未重放事务日志。"
                            "受读取范围或页格式限制的表仅列出可确认的结构。")
    def document(self,p):
        n=pp.basename(p).lower()
        t=self.t
        if n.endswith(('.db','.sqlite','.sqlite3','.db3','.sql','.sql.gz')):
            if re.search(r'(?i)(credential|secret|session|password|token|auth|keyring|cookie|config\.db|login data)',n):return
            self.hint('数据文件',pp.basename(p),'SQL 备份' if '.sql' in n and not '.sqlite' in n else 'SQLite 候选',p,
                      '按文件名识别。可在文件列表对该文件单独分析。','线索')
            if not self.deep:
                # Index small, uncompressed files belonging to configured sites.
                # Do not let snapshots exhaust the quick analysis budget.
                if self.quick_databases>=3 or n.endswith('.gz') or t.size(p)>t.maxfile or t.size(p)+65536>t.limit-t.bytes:
                    return
                for site in self.r['sites']:
                    root=(site.get('root') or '').rstrip('/')
                    if pp.basename(root) in ('public','dist','html','web') and root.count('/')>=4:
                        root=pp.dirname(root)
                    if root.startswith('/') and root.count('/')>=2 and p.startswith(root+'/'):
                        self.quick_databases+=1
                        return super().document(p)
                return
        if n.endswith(('.jar','.war')):
            self.hint('组件','Java 程序包',pp.basename(p),p,'按文件名识别。深入分析可读取包内依赖。','线索')
            if t.size(p)<=512*MIB:self.jar(p)
            else:self.warn(p,'归档过大，未读取目录')
            return
        if n in ('database.php','settings.py','config.py','config.php','config.js','wp-config.php','secrets.py','credentials.php'):return
        if not self.deep and n not in ('composer.json','package.json','gemfile.lock','requirements.txt','pyproject.toml','pom.xml','build.gradle','go.mod','dump.rdb') and not ('workflow' in n and n.endswith('.json')):
            if (self.quick_code>=14 or not re.fullmatch(r'(?:common|crypto|hash|utils?|helper|main|app|worker|index)\.(?:php|py|java|js|go|ts|rb)',n) or t.size(p)>128*1024):return
            self.quick_code+=1
        if t.size(p)>t.maxfile:
            if n.endswith(('.sql','.sql.gz','.db','.sqlite','.sqlite3','.jar','.war')):self.warn(p,'超过单文件读取上限')
            return
        super().document(p)
    def walk(self,p,depth=0):
        if depth>(7 if self.deep else 2) or p in self.visited:return
        if not self.t.allowed(p) or not self.t.isdir(p):return
        if depth==0 or len(self.visited)%16==0:progress('检查应用 · '+clean(p,96))
        super().walk(p,depth)
    def common(self):
        t=self.t
        self.phase('系统信息与运行状态')
        for p in ('/etc/centos-release','/usr/lib/os-release','/etc/os-release','/etc/redhat-release'):
            if not t.exists(p):continue
            with suppress(Exception):
                s=t.text(p,8192)
                m=re.search(r'(?m)^PRETTY_NAME=["\x27]?([^"\n\x27]+)',s)
                if m or 'release' in s.splitlines()[0].lower():
                    self.hint('系统','操作系统',m[1] if m else s.splitlines()[0],p,'系统发行版本声明。')
                    break
        try:system_info(t,self.r)
        except Exception as e:self.warn('系统与连接',e)
        try:inspect_pve(self)
        except Exception as e:self.warn('PVE 虚拟化',e)
        self.phase('应用版本与依赖清单')
        for p,name in [('/www/server/panel','宝塔面板'),('/etc/nginx','Nginx'),('/www/server/nginx','Nginx'),('/etc/apache2','Apache HTTP Server'),('/etc/httpd','Apache HTTP Server'),('/var/lib/mysql','MySQL'),('/www/server/mysql','MySQL'),('/srv/minio','MinIO'),('/var/lib/postgresql','PostgreSQL'),('/var/opt/gitlab/postgresql','PostgreSQL'),('/var/lib/redis','Redis')]:
            if t.isdir(p):self.hint('组件',name,'目录记录',p,'按已部署的目录识别，不能证明服务运行状态。','线索')
        if t.isdir('/www/server/php'):
            for d in t.dirs('/www/server/php'):
                if pp.basename(d).isdigit():self.hint('组件','PHP','.'.join(pp.basename(d)),d,'按安装目录识别。','线索')
        p='/opt/gitlab/embedded/service/gitlab-rails/'
        if t.exists(p+'VERSION'):
            self.hint('框架','GitLab',t.text(p+'VERSION',64).strip(),p+'VERSION','GitLab 版本声明。')
            for n in ['Gemfile.lock','package.json']:
                if t.exists(p+n):self.document(p+n)
        self.phase('网站入口与容器配置')
        for p in ('/var/lib/docker/containers','/docker/containers'):
            if t.isdir(p):self.docker(p)
        try:self.r['sites']=inspect_sites(t,self.r,self.label)
        except Exception as e:self.warn('站点配置',e)
        for name, fn in [('容器配置',enrich_containers),('服务端口',service_info),('部署信息',deployment_info)]:
            try:fn(t,self.r)
            except Exception as e:self.warn(name,e)
        for s in self.r['sites'][:24]:
            path=s.get('root') or ''
            if path.startswith(('/www/wwwroot/','/var/www/','/usr/share/nginx/','/opt/','/srv/','/data/','/app/','/apps/','/www/sites/','/home/')):
                with suppress(ValueError):self.roots.append(normal_path(path))
            match=re.match(r'(/home/[\w.-]+)/[^/]+/(?:data|public|html|dist)$',path)
            if match and 'Docker' in s.get('server',''):
                project=normal_path(match[1])
                for sub in t.dirs(project):
                    if re.fullmatch(r'[\w-]+[-_](?:server|manage|service|api|backend|web)',pp.basename(sub),re.I):
                        self.roots.append(sub)
        self.phase('数据库目录与表结构')
        for p in ('/var/opt/gitlab/postgresql/data','/var/lib/postgresql/data','/var/lib/pgsql/data'):
            if t.isdir(p) and t.exists(p+'/PG_VERSION'):self.database_folder(p)
        if t.isdir('/var/lib/postgresql'):
            for d in list(t.dirs('/var/lib/postgresql'))[:12]:
                if t.exists(d+'/main/PG_VERSION'):self.database_folder(d+'/main')
        for p in sorted(self.extra | {'/var/lib/mysql','/www/server/data','/data/mysql'}):
            if not (p.startswith(('/var/lib/','/data/','/www/','/opt/','/srv/')) or re.fullmatch(r'/(?:root|home/[\w-]+)/(?:mysql|mariadb|postgres)[\w-]*/data',p)) or not t.isdir(p):continue
            if 'PG_VERSION' in t.list(p):
                self.database_folder(p)
                continue
            for sub in list(t.dirs(p))[:60]:self.database_folder(sub)
        self.roots.extend(['/www/wwwroot','/var/www','/usr/share/nginx/html','/usr/local/tomcat/webapps','/app','/apps','/srv','/opt/vsynth','/engine','/projects','/project','/workspace','/www/backup/database'])
        if t.isdir('/opt'):
            # Remi and Software Collections are package trees, not user projects.
            # A configured site root or an explicit SFTP selection still takes priority.
            self.roots.extend(d for d in t.dirs('/opt') if pp.basename(d) not in ('gitlab','aegis','cloudmonitor','containerd','microsoft','remi','rh') and not pp.basename(d).startswith('.'))
    def run(self):
        t=self.t; report=self.r
        try:
            if self.scoped:
                self.phase('所选文件与目录')
                if inspect_pve(self) or scoped_containers(self):pass
                elif t.isdir(t.scope):self.roots.append(t.scope)
                elif t.exists(t.scope):
                    report['checked']+=1
                    if t.scope.lower().endswith('.ibd'):
                        record=innodb(t,t.scope,self.budget)
                        self.add_db(db('InnoDB',pp.basename(t.scope),t.scope,[record],'物理页采样，未重放事务日志。'))
                    else:self.document(t.scope)
                else:self.warn(t.scope,'路径不可用或为符号链接')
            else:self.common()
            self.phase('服务配置与历史日志')
            checks(self)
            self.phase('项目文件与应用归档')
            for p in self.roots:
                try:self.walk(p)
                except Exception as e:self.warn(p,e)
            if self.deep:
                self.phase('业务统计与数据核对')
                try:payment_info(t,report)
                except Exception as e:self.warn('业务表统计',e)
                checks(self,late=True)
                if not self.scoped:self.complete_innodb()
                enrich_tree(t,report,self.label)
                self.phase('登录事件复核')
                try:account_events(t,report)
                except Exception as e:self.warn('登录事件复核',e)
        except Cancelled:raise
        except Halt as e:self.warn('部分结果',str(e))
        except Exception as e:self.warn('部分内容读取失败',e)
        self.phase()
        report['collection']=dict(stages=self.steps,readLimit=t.limit,folderLimit=t.maxdirs,
                                  requests=t.requests,errors=t.errors)
        if t.errors:self.warn('读取受限',str(t.errors)+' 项 · '+'、'.join(sorted(t.issues)))
        finish_info(report)
        if not any((report['items'],report['databases'],report['sites'],report['basicInfo'])):
            report['warnings'].append('当前范围内没有可确认的应用。可在 SFTP 打开实际项目目录后再分析。')
        for source in report['databases']:
            if source['path'] in t.file_hashes:source['sourceSha256']=t.file_hashes[source['path']]
            for tab in source['tables']:
                if tab['path'] in t.file_hashes:tab['sourceSha256']=t.file_hashes[tab['path']]
        report.update(readBytes=t.bytes,folders=t.dirs_read)
        return report

def analyze(client,label,deep,root,stop,onprogress,opened):
    token=progress_sink.set(onprogress)
    try:
        progress('正在打开只读 SFTP 通道')
        from transport import _sftp_session
        with _sftp_session(client) as sftp:
            opened(sftp)
            if stop.is_set():raise Cancelled()
            t=SftpTree(sftp,stop,deep,root)
            start=time.monotonic()
            data=RemoteReader(t,clean(label),deep).run()
            # Use the authenticated socket, with no additional address lookup.
            with suppress(OSError, AttributeError, TypeError, ValueError):
                peer=client.get_transport().getpeername()
                data['sshPeer']=dict(host=clean(peer[0],128), port=int(peer[1]))
            data['elapsed']=round(time.monotonic()-start,1)
            return data
    finally:
        progress_sink.reset(token)
