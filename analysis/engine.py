"""XYZ-SSH evidence reader. Static, local analysis. No networking or code execution."""
import sys, json, re, os, hashlib, zipfile, io, collections, time, posixpath as pp
from datetime import datetime, timezone
from pathlib import Path
from contextvars import ContextVar
from records import sqlite_summary,sql_summary,pg_summary,innodb,db
from myisam import catalog as myisam_catalog

progress_sink = ContextVar('progress_sink', default=None)
def progress(s):
    sink = progress_sink.get()
    if sink: sink(s)
    else: print(s,file=sys.stderr,flush=True)
def basename(p):return pp.basename(p)
def clean(x,n=150):
    return re.sub(r'[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069\ud800-\udfff]','',str(x))[:n]
def version(s):
    m=re.search(r'(?<!\d)\d+(?:\.\d+){1,4}(?:\.(?:RELEASE|Final))?',str(s))
    return m[0] if m else ''
def rawjson(t,p):
    if t.size(p)>8*1024**2:return {}
    doc=json.loads(t.text(p,8*1024**2))
    return doc if isinstance(doc,dict) else {}
def eformat(x):return f'{x:,}'
def summary(r):
    def add(q,a,path,method):
        r['questions'].append(dict(q=q,a=a,path=path,method=method))
    def findings(group):return [x for x in r['items'] if x['kind']==group]
    tech=findings('框架')
    if tech:
        values=list(dict.fromkeys(x['title']+' '+x['value'] for x in tech))
        add('应用使用哪些框架或平台？','、'.join(values[:10]),tech[0]['path'],'依据版本声明、依赖清单和包内目录。展开「应用栈」逐项复核。')
    jars=[x for x in tech if x['title']=='Spring Boot']
    if jars:
        add('多个服务是否使用同一版 Spring Boot？','、'.join(sorted(set(x['value'] for x in jars)))+'，共 '+str(len(jars))+' 个包',jars[0]['path'],'按 JAR 内 BOOT-INF/lib 的 spring-boot 依赖归类。')
    docker=findings('容器')
    if docker:
        add('服务器上有多少份 Docker 容器配置？',str(len(docker))+' 份，'+ '、'.join(x['title'] for x in docker[:9]),docker[0]['path'],'按独立 config.v2.json 计数。需要另行核对容器运行状态。')
    algo=findings('算法')
    if algo:
        add('应用代码或依赖中有哪些算法标记？','、'.join(dict.fromkeys(x['title'] for x in algo)),algo[0]['path'],'区分加密、摘要、签名和口令散列。静态标记不能证明具体数据的处理方式。')
    flows=collections.defaultdict(list)
    for x in findings('工作流'):
        flows[(x['title'],x['value'])].append(x)
    for (name,nodes),copies in flows.items():
        note=f" · {len(copies)} 处的节点统计相同，未比较完整内容。" if len(copies)>1 else ""
        add(name+' 包含哪些节点？',nodes,' ↔ '.join(x['path'] for x in copies[:4]),copies[0]['basis']+note)
    if r.get('sites'):
        visible=[s for s in r['sites'] if s.get('entry')]
        if visible:
            add('哪些网站入口可以从配置和文件同时确认？','、'.join(dict.fromkeys(s['name']+' → '+s['entry'] for s in visible[:12])),visible[0]['path'],'按根目录、默认入口和容器挂载核对。入口文件可读不能证明站点已启用。')
    for x in findings('关联'):
        add(x['title'],x['value'],x['path'],x['basis'])
    for pack in r['databases']:
        if pack['engine']=='SQLite' and pack['name']!='workbench.db' and len(r['databases'])>2:continue
        tables=pack['tables']
        useful=[x for x in tables if x['rows'] is not None]
        if not useful:continue
        best=max(useful,key=lambda x:x['rows'])
        unit=pack['engine']
        if 'PostgreSQL' in unit:
            a='、'.join(x['name']+' ≈ '+str(x['rows']) for x in useful if x['name'] in ('projects','users','events','namespaces','issues'))
            if a:add('GitLab 业务表有哪些记录？' if any(t['title']=='GitLab' for t in tech) else '核心业务表有哪些记录？',a,pack['path'],pack['note'])
        elif pack['name']=='workbench.db':
            for x in tables:
                if x['name'] in ('runs','shares','downloads'):
                    add({'runs':'提交了多少次运行？','shares':'有多少条分享记录？','downloads':'下载请求有多少条？其中多少条标记为完成？'}[x['name']],f"{x['rows']} 条  "+x['note'],pack['path']+' · '+x['name'],pack['note'])
        else:
            add(f"{pack['name']} 中哪张表的已统计记录最多？",best['name']+' · '+eformat(best['rows'])+' 条',best['path'] or pack['path'],pack['note'])
    for dump in (p for p in r['databases'] if p['engine']=='SQL 备份'):
        for space in (p for p in r['databases'] if p['engine']=='InnoDB' and p['name'] in dump['name']):
            pairs=[(a,b) for a in dump['tables'] for b in space['tables'] if a['name']==b['name'] and b['rows'] is not None and a['rows']!=b['rows']]
            if pairs:
                a,b=max(pairs,key=lambda e:abs(e[0]['rows']-e[1]['rows']))
                add(a['name']+' 的备份与物理页统计是否一致？',f"备份 {a['rows']:,} · 物理页 {b['rows']:,}，相差 {abs(a['rows']-b['rows']):,} 条",dump['path']+' ↔ '+b['path'],'两类数据的时间点和统计方法不同。差值不能直接解释为删除数。')

TOKENS={
 'MD5':('摘要',r'\b(?:md5|md5_file|hashlib\.md5|MD5Digest)\s*\('),
 'SHA-1':('摘要',r'\b(?:sha1|sha1_file)\s*\('),
 'SHA-256':('摘要',r'\bsha256\s*\(|\bhash\s*\(\s*["\x27]sha256'),
 'SHA-512':('摘要',r'\bsha512\s*\(|\bhash\s*\(\s*["\x27]sha512'),
 'HMAC':('消息认证',r'\b(?:hash_hmac|hmac\.new|createHmac)\s*\('),
 'AES':('对称加密',r'\bAES\.(?:new|encrypt|decrypt)|\bAES(?:-\d+)?-(?:gcm|cbc|ecb|ctr)\b|Cipher\.getInstance\(\s*["\x27]AES'),
 'RSA':('非对称算法',r'\b(?:RSA\.(?:new|encrypt|decrypt|generate)|openssl_(?:private|public)_(?:decrypt|encrypt))\s*\(|getInstance\(\s*"RSA'),
 'bcrypt':('口令散列',r'\b(?:BCryptPasswordEncoder|bcrypt\.(?:hashpw|gensalt)|PASSWORD_BCRYPT|bcrypt\.hash)\b'),
 'Argon2':('口令散列',r'\b(?:Argon2PasswordEncoder|PASSWORD_ARGON2I|PASSWORD_ARGON2ID|argon2\.hash)\b'),
 'PBKDF2':('密钥派生',r'\b(?:pbkdf2_hmac|PBKDF2WithHmac\w+|pbkdf2Sync)\b'),
 'PHP password_hash':('口令散列接口',r'\bpassword_hash\s*\('),
 'OpenSSL':('加解密接口',r'\bopenssl_(?:encrypt|decrypt)\s*\(')
}
RULES=[(key,kind,re.compile(pat,re.I)) for key,(kind,pat) in TOKENS.items()]
class Reader:
    def __init__(self,p):
        self.path=p
        self.r=dict(format='XYZ-SSH/1',name=clean(p.name),timestamp=datetime.now(timezone.utc).isoformat(timespec='seconds'),size=p.stat().st_size if p.is_file() else 0,volumes=[],items=[],databases=[],questions=[],warnings=[],checked=0)
        self.seen=set(); self.budget=[650*1024**2]; self.maxtext=50*1024**2
    def hint(self,k,title,value,path,basis,level='明确'):
        path=clean(path,450)
        key=(self.label,k,title,path)
        if key in self.seen or len(self.r['items'])>=1000:return
        self.seen.add(key)
        self.r['items'].append(dict(kind=k,title=clean(title),value=clean(value,400),path=path,basis=clean(basis,450),level=level,volume=self.label))
    def warn(self,p,e):
        if len(self.r['warnings'])<35:self.r['warnings'].append(clean(p,230)+' · '+(type(e).__name__ if isinstance(e,Exception) else e))
    def add_db(self,d):
        d['volume']=self.label
        self.r['databases'].append(d)
    def marker(self,p,text):
        if not text:return
        for name,k,pat in RULES:
            m=pat.search(text)
            if m:
                line=text.count('\n',0,m.start())+1
                self.hint('算法',name,k,p,'第 '+str(line)+' 行 · 静态调用或常量标记，未执行代码。','线索')
    def jar(self,p):
        with getattr(self.t,'archive',self.t.open)(p) as fh, zipfile.ZipFile(fh) as z:
            files=z.infolist()
            if len(files)>50000:raise ValueError('oversized')
            self.hint('组件','Java 归档',basename(p),p,f'{len(files)} 个归档条目，只读解析中央目录。')
            for tag,title in [('spring-boot','Spring Boot'),('spring-core','Spring'),('mybatis','MyBatis'),('shiro-core','Apache Shiro'),('netty-all','Netty'),('spring-security-core','Spring Security'),('mysql-connector-java','MySQL Connector/J'),('hibernate-core','Hibernate')]:
                match=next((x for x in files if re.search('/'+tag+r'-\d[^/]*\.jar$',x.filename)),None)
                if match:self.hint('框架' if title in ('Spring Boot','MyBatis','Spring','Apache Shiro') else '组件',title,version(match.filename.split('/')[-1]),p,match.filename)
            # Restrict constant names to a closed vocabulary. No arbitrary strings are retained.
            if not getattr(self,'deep',True):return
            marks=set()
            limit=12*1024**2
            for x in files:
                if not x.filename.startswith(('BOOT-INF/classes/','WEB-INF/classes/')) or not x.filename.endswith('.class') or x.file_size>700000 or x.file_size>limit:continue
                if x.compress_size>2*1024**2:continue
                b=z.read(x); limit-=len(b)
                for token,kind in [('MD5','摘要'),('SHA-1','摘要'),('SHA-256','摘要'),('AES','对称加密'),('RSA','非对称算法'),('BCryptPasswordEncoder','口令散列')]:
                    if token not in marks and (b'\x01'+len(token).to_bytes(2,'big')+token.encode() in b or (token=='BCryptPasswordEncoder' and b'/BCryptPasswordEncoder' in b)):
                        self.hint('算法',token,kind,p+'!/'+x.filename,'业务类中有此常量名，不代表实际调用。','线索')
                        marks.add(token)
    def docker(self,folder):
        for sub in self.t.dirs(folder):
            p=sub+'/config.v2.json'
            if not self.t.exists(p):continue
            try:
                data=rawjson(self.t,p)
                cfg=data.get('Config') or {}
                image=cfg.get('Image') or ''
                if not image:continue
                title=data.get('Name','').lstrip('/') or basename(sub)[:12]
                mounts=data.get('MountPoints') or {}
                self.hint('容器',title,image,p,str(len(mounts))+' 个挂载项 · 来自容器配置，未读取环境变量的值用于报告。')
                for dest,node in mounts.items():
                    if dest in ('/var/lib/mysql','/var/lib/postgresql/data','/data'):
                        source=node.get('Source','')
                        if source.startswith('/') and self.t.isdir(source):self.extra.add(source)
            except Exception as exc:self.warn(p,exc)


    def document(self,p):
        t=self.t
        n=basename(p).lower()
        low=p.lower()
        size=t.size(p)
        if n.endswith(('.jar','.war')) and size<=400*1024**2:
            self.jar(p);return
        if n.endswith(('.sql','.sql.gz')):
            if n in ('default.sql','system.sql') or '/vendor/' in p:return
            d=sql_summary(t,p)
            if d['tables']:self.add_db(d)
            return
        if n.endswith(('.db','.sqlite','.sqlite3','.db3')):
            if t.read(p,16)==b'SQLite format 3\0':self.add_db(sqlite_summary(t,p))
            return
        if n=='dump.rdb':
            if t.read(p,5)==b'REDIS':self.hint('组件','Redis','RDB '+t.read(p,9)[5:9].decode('ascii','replace'),p,'由 RDB 文件头识别。')
            return
        if n in ('composer.json','package.json'):
            d=rawjson(t,p)
            for key in ['require','dependencies','devDependencies']:
                items=d.get(key,{})
                if not isinstance(items,dict):continue
                for dep,name in [('vue','Vue'),('react','React'),('next','Next.js'),('express','Express'),('laravel/framework','Laravel'),('topthink/framework','ThinkPHP'),('symfony/framework-bundle','Symfony'),('nuxt','Nuxt'),('@angular/core','Angular'),('koa','Koa'),('@nestjs/core','NestJS')]:
                    if dep in items:
                        v=str(items[dep])
                        self.hint('框架',name,v if re.fullmatch(r'[\d .^~><*|=\-a-zA-Z]{1,30}',v) else '声明依赖',p,key+' · '+dep+'，声明范围不等同实际安装版本。','声明')
            return
        if n=='gemfile.lock':
            s=t.text(p)
            for dep,title in [('rails','Ruby on Rails'),('redis','Redis 客户端'),('pg','PostgreSQL 客户端'),('bcrypt','bcrypt')]:
                m=re.search(r'(?m)^    '+dep+r' \(([\d.]+)\)',s)
                if m:self.hint('算法' if dep=='bcrypt' else '框架' if dep=='rails' else '组件',title,m[1],p,'Gemfile.lock 中的依赖锁定版本。','依赖')
            return
        if n.endswith('.json') and ('workflow' in low or self.label=='文件') and size<4000000:
            d=rawjson(t,p)
            types=[str(x.get('type','')) for x in d.get('nodes',[]) if isinstance(x,dict)]
            if not types:types=[str(x['class_type']) for x in d.values() if isinstance(x,dict) and 'class_type' in x]
            if types:
                self.hint('工作流',n,'、'.join(k+' × '+str(v) for k,v in collections.Counter(types).most_common(14)),p,str(len(types))+' 个节点 · 仅比较节点类别，不显示提示词。')
            return
        if n in ('requirements.txt','pyproject.toml','pom.xml','build.gradle','go.mod'):
            s=t.text(p,300000)
            for name,regex in [('Django',r'\bdjango\b'),('Flask',r'\bflask\b'),('FastAPI',r'\bfastapi\b'),('Spring Boot',r'\bspring-boot-starter'),('Gin',r'gin-gonic/gin\b'),('PyTorch',r'\btorch\b')]:
                match=re.search(regex+r'(?:[ \t=~><v]*([\d.]+))?',s,re.I)
                if match:self.hint('框架',name,match[1] or '声明依赖',p,'项目依赖清单','声明')
        if n.endswith(('.py','.php','.java','.js','.ts','.go','.cs','.rb')) and size<=1024**2 and not n.endswith('.min.js') and self.maxtext>0:
            if '/thinkphp/' in low or '/static/' in low or '/dist/' in low or n=='database.php':return
            self.maxtext-=size
            text=t.text(p)
            self.marker(p,text)
            if n.endswith('.py'):
                for name,pat in [('Django','django'),('Flask','flask'),('FastAPI','fastapi'),('Python http.server','http.server')]:
                    if re.search(r'(?m)^\s*(?:from|import)\s+'+re.escape(pat)+r'\b',text):
                        self.hint('框架' if name!='Python http.server' else '组件',name,'Python',p,'源码 import 声明。')
    def myisam_folder(self,folder):
        if basename(folder).lower() in ('mysql','sys','performance_schema','information_schema'):return
        pack=myisam_catalog(self.t,folder,self.budget)
        if pack:self.add_db(pack)
    def database_folder(self,folder):
        if folder in self.db_seen:return
        self.db_seen.add(folder)
        self.myisam_folder(folder)
        ibds=[p for p in self.t.files(folder) if p.lower().endswith('.ibd') and basename(p).lower() not in ('mysql.ibd','sys.ibd')]
        if ibds and basename(folder) not in ('mysql','performance_schema','sys'):
            progress('统计 InnoDB 表空间')
            records=[]
            for p in sorted(ibds)[:320]:
                try:records.append(innodb(self.t,p,self.budget))
                except Exception as e:self.warn(p,e)
            if records:self.add_db(db('InnoDB',basename(folder) or '表空间',folder,records,'16 KiB 紧凑页中聚簇索引的非删除标记记录，未重放事务日志。FRM 字段来自元数据候选，SDI 来自字典。'))
        if self.t.exists(folder.rstrip('/')+'/PG_VERSION') and self.t.isdir(folder.rstrip('/')+'/base'):
            progress('读取 PostgreSQL 物理目录')
            for d in pg_summary(self.t,folder.rstrip('/')):self.add_db(d)
    def walk(self,folder,depth=0):
        if folder in self.visited or depth>9:return
        self.visited.add(folder)
        if len(self.visited)>3500 or self.r['checked']>25000:
            if not self.limited:
                self.warn(folder,'达到快速分析范围上限');self.limited=True
            return
        t=self.t; names=t.list(folder)
        if 'config.v2.json' in names and not getattr(self,'scoped',False):self.docker(pp.dirname(folder));return
        if 'PG_VERSION' in names or any(x.lower().endswith(('.ibd','.myi')) for x in names):
            self.database_folder(folder)
            if 'PG_VERSION' in names or basename(folder) in ('mysql','sys','performance_schema'):return
        for sub in ('thinkphp','ThinkPHP','core','Core',''):
            if sub and sub not in names:continue
            if not sub and 'ThinkPHP.php' not in names:continue
            for entry in (('base.php','ThinkPHP.php') if sub.lower()=='thinkphp' else ('ThinkPHP.php',)):
                path=pp.join(folder,sub,entry)
                if not t.exists(path) or t.isdir(path):continue
                try:source=t.text(path,32768)
                except (OSError,ValueError):continue
                m=re.search(r"""(?m)^\s*(?:const\s+THINK_VERSION\s*=|define\s*\(\s*['"]THINK_VERSION['"]\s*,)\s*['"](\d+(?:\.\d+){1,3}(?:[-.][a-zA-Z0-9]+)?)['"]""",source)
                if m or entry=='base.php':
                    self.hint('框架','ThinkPHP',m[1] if m else '目录结构',path,'框架入口的 THINK_VERSION 常量。' if m else '框架目录和入口文件。')
        if 'comfy' in names and 'nodes.py' in names and 'main.py' in names:
            v=pp.join(folder,'comfyui_version.py')
            self.hint('框架','ComfyUI',(version(t.text(v,350)) if t.exists(v) else '') or 'Python',v if t.exists(v) else folder,'由 comfy、nodes.py 和 main.py 组合识别。')
            if t.exists(pp.join(folder,'requirements.txt')):self.document(pp.join(folder,'requirements.txt'))
            return
        if 'artisan' in names and 'bootstrap' in names:self.hint('框架','Laravel','PHP',folder,'artisan 和 bootstrap 目录。','线索')
        if 'wp-includes' in names and 'wp-content' in names:self.hint('框架','WordPress','PHP',folder,'WordPress 标准目录组合。')
        if 'package.json' in names or 'composer.json' in names or 'pom.xml' in names:self.hint('组件','项目清单',basename(folder) or '项目根目录',folder,'存在可解析的依赖清单。')
        if 'docker-compose.yml' in names or 'compose.yaml' in names:self.hint('组件','Docker Compose','部署描述',folder,'存在编排文件，未启动容器。')
        if '/output/' in folder or '/input/' in folder:
            media=[x for x in names if x.lower().endswith(('.mp4','.mov','.wav','.webm','.avi','.mkv'))]
            if media:self.hint('媒体','输出文件' if '/output/' in folder else '输入文件',str(len(media))+' 项',folder,'按媒体文件后缀汇总。')
        for p in t.files(folder):
            if basename(p).startswith('.'):continue
            self.r['checked']+=1
            try:self.document(p)
            except Exception as exc:self.warn(p,exc)
        for d in t.dirs(folder):
            n=basename(d).lower()
            if n.startswith(('.','#')) or n in ('node_modules','__pycache__','venv','vendor','runtime','static','log','logs','uploads','bower_components','build','cache','jdk','lib64','lib','bin','test','tests','ssl','keys','certs','mysql','sys','performance_schema','thinkphp','plugins','proc','dev','overlay2','wp-includes','jre','userdata','recycle_bin','webview','tmp','temp','docker','datafile') or n.startswith(('jdk','jre-')):continue
            self.walk(d,depth+1)


    def volume(self,t,label,entry):
        self.t=t; self.label=label; self.db_seen=set(); self.extra=set(); self.visited=set(); self.limited=False
        if entry!='/':
            if entry.lower().endswith('.ibd'):
                row=innodb(t,entry,self.budget)
                self.add_db(db('InnoDB',basename(entry),entry,[row],'聚簇索引物理页统计，不含删除标记。'))
            else:self.document(entry)
            self.r['checked']+=1
            return
        if t.exists('/etc/os-release') or t.exists('/etc/centos-release') or t.exists('/usr/lib/os-release'):
            for path in ('/etc/centos-release','/etc/os-release','/usr/lib/os-release'):
                if not t.exists(path):continue
                content=t.text(path,8000)
                m=re.search(r'(?m)^PRETTY_NAME=["\x27]?([^"\n\x27]+)',content)
                self.hint('系统','操作系统',m[1] if m else content.splitlines()[0],path,'系统发行信息。')
                break
        if t.exists('/etc/fstab'):
            for line in t.text('/etc/fstab',50000).splitlines():
                fields=line.strip().split()
                if len(fields)>2 and fields[0].startswith('/dev/') and fields[1].startswith('/') and fields[1]!='/':
                    self.hint('系统','挂载配置',fields[0]+' → '+fields[1],'/etc/fstab','文件系统类型 '+fields[2]+'。逻辑卷中的路径按卷根目录显示。')
        if t.isdir('/www/server/panel'):
            self.hint('组件','宝塔面板','BT Panel','/www/server/panel','面板目录及站点配置。')
            for p in ('/www/server/panel/data/default.db','/www/server/panel/data/system.db'):
                if t.exists(p):
                    try:self.document(p)
                    except Exception as e:self.warn(p,e)
        for path,title in [('/www/server/nginx','Nginx'),('/etc/nginx','Nginx'),('/etc/apache2','Apache HTTP Server'),('/etc/httpd','Apache HTTP Server'),('/srv/minio','MinIO'),('/var/lib/mysql','MySQL'),('/www/server/mysql','MySQL')]:
            if t.isdir(path):self.hint('组件',title,'目录记录',path,'发现组件安装目录或数据目录，不能据此断定运行状态。','线索')
        if t.isdir('/www/server/php'):
            for d in t.dirs('/www/server/php'):
                if basename(d).isdigit():self.hint('组件','PHP','.'.join(basename(d)),d,'按安装目录命名识别。','线索')
        for p in ('/opt/gitlab/embedded/service/gitlab-rails/VERSION','/var/opt/gitlab/gitlab-rails/VERSION'):
            if t.exists(p):
                self.hint('框架','GitLab',version(t.text(p,100)),p,'部署包 VERSION 文件。'); break
        for p in ['/opt/gitlab/embedded/service/gitlab-rails/Gemfile.lock','/opt/gitlab/embedded/service/gitlab-rails/package.json','/var/opt/gitlab/redis/dump.rdb','/var/lib/redis/dump.rdb']:
            if t.exists(p):self.document(p)
        for p in ('/var/lib/docker/containers','/docker/containers','/containers'):
            if t.isdir(p):self.docker(p)
        for p in ['/var/opt/gitlab/postgresql/data','/var/lib/pgsql/data','/var/lib/postgresql/data']:
            if t.isdir(p):self.database_folder(p)
        for p in ['/var/lib/postgresql','/var/lib/pgsql']:
            if t.isdir(p):
                for d in t.dirs(p):
                    for end in ('/main','/data'):
                        if t.isdir(d+end):self.database_folder(d+end)
        for p in ('/var/lib/mysql','/www/server/data','/root/mysql-master/data','/data/mysql'):
            if t.isdir(p):self.extra.add(p)
        for p in sorted(self.extra):
            self.database_folder(p)
            for child in t.dirs(p):
                if basename(child) not in ('mysql','performance_schema','sys'):self.database_folder(child)
            if t.exists(p+'/dump.rdb'):self.document(p+'/dump.rdb')
        roots=['/www/backup/database','/www/wwwroot','/var/www','/var/opt/gitlab/backups','/usr/share/nginx/html','/usr/local/tomcat/webapps','/home','/srv','/engine','/app','/data','/apps','/workspace','/project','/projects']
        if t.isdir('/opt'):
            roots.extend(p for p in t.dirs('/opt') if basename(p) not in ('gitlab','gitlab-ce','aegis','cloudmonitor'))
        system=t.isdir('/etc') and (t.isdir('/usr') or t.isdir('/var'))
        if not system:
            if t.isdir('/grub') and not t.isdir('/engine'):return
            self.walk('/')
        else:
            for p in roots:
                if t.isdir(p):
                    progress('检查应用和数据库目录 · '+p)
                    self.walk(p)
        # Compare media fingerprints across volume boundaries; filenames and matches only.
        for root in ['/var/www','/engine/output','/opt/vsynth/engine/output']:
            if not t.isdir(root):continue
            for d in [root]+list(t.dirs(root))[:40]:
                for p in t.files(d):
                    if not p.lower().endswith(('.mp4','.webm','.mov')) or not 0<t.size(p)<=100*1024**2:continue
                    if t.size(p)>self.media_budget:continue
                    self.media_budget-=t.size(p)
                    with t.open(p) as f: digest=hashlib.file_digest(f,'sha256').hexdigest()
                    if digest in self.media and self.media[digest]!=p:
                        self.hint('关联','不同目录中是否存在内容相同的成片？',basename(self.media[digest])+' = '+basename(p),self.media[digest]+' ↔ '+p,'完整文件 SHA-256 相同 · '+digest)
                    else:self.media[digest]=p
    def run(self):
        from sources import sources
        before=self.path.stat()
        self.media={};self.media_budget=512*1024**2
        progress('只读打开检材，识别分区和逻辑卷')
        for tree,label,entry in sources(self.path,self.r):
            progress('正在读取 '+label)
            try:self.volume(tree,label,entry)
            except Exception as e:self.warn(label,e)
        progress('交叉核对并生成练习题')
        summary(self.r)
        if not self.r['items'] and not self.r['databases']:
            self.r['warnings'].append('未找到可识别的应用或数据库。当前为快速分析，不等于不存在。')
        stat=self.path.stat()
        if (before.st_size,before.st_mtime_ns)!=(stat.st_size,stat.st_mtime_ns):self.warn('源文件','读取期间发生变动')
        self.r['sourceModified']=int(stat.st_mtime)
        return self.r

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf8',errors='replace')
    sys.stderr.reconfigure(encoding='utf8',errors='replace')
    try:
        src=Path(sys.argv[1])
        if str(src).startswith(('\\\\','//')) or not src.is_absolute():raise ValueError('请使用本地路径')
        result=Reader(src.resolve(strict=True)).run()
        print(json.dumps(result,ensure_ascii=False,separators=(',',':')))
    except Exception as exc:
        progress('无法读取检材。请核对文件格式、访问权限和分段完整性。'+type(exc).__name__)
        sys.exit(1)

