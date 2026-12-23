"""Read-only Linux host facts and service configuration for SSH reports."""
from datetime import datetime, timezone, timedelta
import re
from case_operations import read_all, MIB
from engine import clean

SYSTEM='系统与连接'
PORTS='服务端口'
SITE='网站与应用'
AUDIT='日志与活动'
BUSINESS='数据库与业务'
FILES='文件与存储'
WORK='工作台'
ORDER=[SYSTEM, PORTS, 'PVE 虚拟化', SITE, AUDIT, BUSINESS, FILES, WORK]
CHINA=timezone(timedelta(hours=8))


def add(report, group, title, value, path, basis, status='已核实', sensitive=False):
    if value in ('',None):return
    title, value = clean(title,125), clean(str(value),2048)
    info=report.setdefault('basicInfo',[])
    if len(info)>=280 or any(e['group']==group and e['title']==title and e['value']==str(value) for e in info):
        return
    info.append(dict(group=group,title=title,value=value,
                     path=clean(path,1024),basis=clean(basis,1200),status=status,sensitive=bool(sensitive)))


def read_text(t,path,limit=128*1024):
    try:return read_all(t,path,limit).decode('utf-8-sig','replace').replace('\r\n','\n').strip()
    except (ValueError,OSError):return ''


def _proc(t,path,n=1024):
    """Linux procfs files have zero stat length. Read only this fixed set of telemetry."""
    if path not in ('/proc/sys/kernel/osrelease','/proc/uptime','/proc/stat','/proc/meminfo','/proc/cpuinfo'):
        return ''
    if not t.allowed(path) or t.bytes+n>t.limit or not t.exists(path) or t.isdir(path):return ''
    try:
        t.check()
        t.requests+=1
        with t.sftp.open(path,'rb') as stream:
            data=stream.read(n)
            t.bytes+=len(data)
            return data.decode('ascii','replace').replace('\r\n','\n').strip()
    except (OSError,ValueError):return ''


def _boot_log(t):
    for path in ('/var/log/dmesg','/var/log/messages','/var/log/syslog'):
        raw=read_text(t,path,2*MIB)
        matches=re.findall(r'\bLinux version ([0-9][\w.+~-]{1,128})(?= )',raw)
        if matches:return matches[-1],path
    return '',''


def system_info(t,report):
    if t.scope!='/':return
    for x in report['items']:
        if x['kind']=='系统' and x['title']=='操作系统':
            add(report,SYSTEM,'操作系统',x['value'],x['path'],x['basis'])
            break
    p='/proc/sys/kernel/osrelease'
    kernel=_proc(t,p)
    if re.fullmatch(r'[0-9][\w.+~-]{1,128}',kernel):
        add(report,SYSTEM,'内核版本',kernel,p,'当前服务器内核的 osrelease。','实时')
    else:
        kernel,p=_boot_log(t)
        if kernel:add(report,SYSTEM,'内核版本',kernel,p,'最后一条 Linux version 启动记录。','启动日志')
    host=read_text(t,'/etc/hostname',4096)
    if re.fullmatch(r'[\w.-]{1,253}',host):
        add(report,SYSTEM,'主机名',host,'/etc/hostname','系统持久化主机名。','配置')
    tz=read_text(t,'/etc/timezone',512)
    path='/etc/timezone'
    if not tz:
        path='/etc/localtime'
        target=t.link_target(path)
        if target.startswith('/usr/share/zoneinfo/'):tz=target.removeprefix('/usr/share/zoneinfo/')
    if re.fullmatch(r'[A-Za-z][\w+/-]{0,95}',tz):
        add(report,SYSTEM,'系统时区',tz,path,'读取服务器时区记录或本地时间链接。','配置')
    up=re.match(r'^(\d{1,11})\.\d+\s',_proc(t,'/proc/uptime'))
    if up:
        days,rem=divmod(int(up[1]),86400)
        add(report,SYSTEM,'运行时间',f'{days} 天 {rem//3600} 小时 {rem%3600//60} 分钟','/proc/uptime','采集时读取的开机时长。','实时')
    boot=re.search(r'(?m)^btime (\d{9,10})$',_proc(t,'/proc/stat',128*1024))
    if boot:
        stamp=datetime.fromtimestamp(int(boot[1]),CHINA)
        add(report,SYSTEM,'最近开机',stamp.strftime('%Y-%m-%d %H:%M:%S')+' 北京时间','/proc/stat','以 btime 换算 UTC+8。','实时')
    else:
        # Only accept Linux utmp's complete 384-byte BOOT_TIME records.
        try:history=read_all(t,'/var/log/wtmp',512*1024)
        except (OSError,ValueError):history=b''
        if history and len(history)%384==0:
            for i in range(len(history)-384,-1,-384):
                if history[i:i+2]!=b'\x02\0' or history[i+44:i+51]!=b'reboot\0':continue
                seconds=int.from_bytes(history[i+340:i+344],'little')
                if 946684800<=seconds<2**31:
                    stamp=datetime.fromtimestamp(seconds,CHINA)
                    add(report,SYSTEM,'最近开机记录',stamp.strftime('%Y-%m-%d %H:%M:%S')+' 北京时间',
                        '/var/log/wtmp','最后一条可见的 BOOT_TIME 记录，不能推算当前运行时长。','历史日志')
                    break
    mem=_proc(t,'/proc/meminfo',4096)
    values={k:int(v) for k,v in re.findall(r'(?m)^(MemTotal|MemAvailable):\s+(\d{1,16}) kB',mem)}
    if values.get('MemTotal'):
        total=values['MemTotal']
        msg=f'{total/1048576:.2f} GiB'
        if 'MemAvailable' in values:msg+=f" · 可用 {values['MemAvailable']/1048576:.2f} GiB"
        add(report,SYSTEM,'内存',msg,'/proc/meminfo','系统可用内存为内核采集时的估计值。','实时')
    cpu=_proc(t,'/proc/cpuinfo',128*1024)
    model=re.search(r'(?m)^(?:model name|Hardware)\s*:\s*([ -~]{2,160})$',cpu)
    if model:add(report,SYSTEM,'处理器',model[1],'/proc/cpuinfo','首个可识别的处理器型号。','实时')
    ssh='/etc/ssh/sshd_config'
    base=re.split(r'(?im)^\s*Match\s+',read_text(t,ssh),1)[0]
    ports=_ports(re.findall(r'(?im)^[ \t]*Port[ \t]+(\d{1,5})[ \t]*(?:#.*)?$',base))
    if ports:add(report,PORTS,'sshd 配置',ports,ssh,'全局 Port 配置，未展开 Include，也未验证实际监听。','配置')
    for path in ('/var/log/auth.log','/var/log/secure'):
        text=read_text(t,path,512*1024 if report['mode']=='quick' else 4*MIB)
        if not text:continue
        ports=_ports(re.findall(r'(?m)\bsshd(?:\[\d+\])?: Server listening on \S+ port (\d{1,5})\.', text))
        if ports:add(report,PORTS,'sshd 历史监听',ports,path,'取服务端监听记录，排除客户端临时端口。','历史日志')
        auth=re.findall(r'(?m)\bsshd(?:-session)?\[\d+\]: (Accepted|Failed) (?:password|publickey|keyboard-interactive(?:/pam)?) for [^\n]{1,320} from \S+ port \d+',text)
        if auth:
            counts=f"成功 {auth.count('Accepted')} 次 · 失败 {auth.count('Failed')} 次"
            add(report,AUDIT,'SSH 认证事件',counts,path,'统计此文件可识别的密码、公钥和交互认证事件，未合并轮转日志。每条事件计一次。','文件统计')


def _ports(values):
    return '、'.join(str(v) for v in sorted({int(p) for p in values if 0<int(p)<=65535})[:24])


def service_info(t,report):
    enabled_cache={}
    for site in report.get('sites',[])[:100]:
        p=site['path']
        if not p.startswith('/') or '..' in p.split('/') or not t.allowed(p):continue
        status='配置'
        if p.startswith(('/etc/nginx/sites-available/','/etc/apache2/sites-available/')):
            enabled=p.replace('/sites-available/','/sites-enabled/',1)
            if enabled not in enabled_cache:
                enabled_cache[enabled]=t.link_target(enabled)==p
            if enabled_cache[enabled]:
                status='启用链接'
                site['relation']=site['relation'].replace('候选配置，启用情况未确认','同名启用链接指向此配置')
            else:
                status='未确认启用'
        value=site.get('ports')
        if not value:continue
        name=site['name']+' · '+site['server'].split(' · ')[-1]
        if 'Docker' in site['server']:name+='（容器内）'
        add(report,PORTS,name,value,p,'此虚拟主机的配置端口，未验证实际监听。',status)
    p='/www/server/panel/data/port.pl'
    port=read_text(t,p,64)
    if re.fullmatch(r'\d{1,5}',port):
        add(report,PORTS,'宝塔面板',_ports([port]),p,'面板管理端口。','配置')
    for p in ('/etc/my.cnf','/etc/mysql/mysql.conf.d/mysqld.cnf','/etc/mysql/mariadb.conf.d/50-server.cnf'):
        text=read_text(t,p)
        sections=re.split(r'(?m)^\s*\[([^\]\n]+)\]\s*$',text)
        for section,config in zip(sections[1::2],sections[2::2]):
            if section.lower() in ('mysqld','mariadb'):
                port=_ports(re.findall(r'(?im)^[ \t]*port\s*=\s*(\d{1,5})[ \t]*(?:[#;].*)?$',config))
                if port:add(report,PORTS,'数据库服务',port,p,'数据库服务端配置中的 port。','配置')


# Convert the independent file parsers' results into field names. Keep the
# evidence path and the verification statement, never ship exercise text.
FIELDS={
  1:(SYSTEM,'操作系统'),2:(SYSTEM,'内核版本'),3:(AUDIT,'最近保存的命令'),
  4:(PORTS,'sshd 历史监听'),5:(AUDIT,'最近远程登录 IP'),6:(SITE,'管理面板'),
  7:(SITE,'面板用户名'),8:(PORTS,'网站服务'),9:(SITE,'网站域名'),10:(SITE,'后台登录地址'),
  11:(BUSINESS,'数据库类型'),12:(BUSINESS,'业务库名'),14:(FILES,'database.php 的 SHA-256'),
  16:(SITE,'登录函数 MD5 调用次数'),17:(BUSINESS,'最早创建的管理员'),18:(AUDIT,'关联设备登录 IP'),
  19:(BUSINESS,'设备记录数'),20:(AUDIT,'关联设备型号'),21:(BUSINESS,'关联联系人号码'),
  22:(BUSINESS,'最早有效记录'),24:(BUSINESS,'通讯录记录数'),25:(AUDIT,'登录最多的管理员昵称'),
  36:(SYSTEM,'服务启动链接数'),37:(SYSTEM,'内核编译时间（北京）'),38:(PORTS,'GitLab HTTP'),39:(AUDIT,'GitLab 登录失败次数'),
  41:(AUDIT,'仓库首次提交（北京）'),42:(SITE,'GitLab root 邮箱'),43:(AUDIT,'仓库归档下载账号'),
  44:(SITE,'Git 远程主机'),45:(PORTS,'后台管理服务'),46:(SITE,'后台 Spring Boot 版本'),
  47:(BUSINESS,'管理员数据表'),50:(BUSINESS,'群消息索引文档数'),51:(BUSINESS,'小雨末 · 登记手机号'),
  52:(BUSINESS,'公告贷款利息'),64:(FILES,'工作流改写前工单'),65:(FILES,'/opt/vsynth 挂载源'),
  66:(SITE,'Nginx 宣传站域名'),67:(BUSINESS,'2026-11-14 发货后改为 SELF 的订单数'),
  68:(AUDIT,'2026-11-14 SSH 密码登录成功次数'),
}
OTHER={
 '站点 promo.mp4':(WORK,'站点成片对应的导出文件'),'站点成片对应':(WORK,'工作台提交账号'),
 '工作台服务使用':(PORTS,'工作台 HTTP 服务'),'站点成片首次':(WORK,'首次完整下载（北京）'),
 '成功运行的最短':(WORK,'成功运行耗时范围'),'下载请求中':(WORK,'已完成的 GET'),
 '出库单共':(BUSINESS,'出库单及货品总量'),'已核对的出库时间':(BUSINESS,'出库时间范围'),
 '项目仓库和':(BUSINESS,'代码仓库与流水线'),'部门、岗位':(BUSINESS,'组织与角色'),
 '备份与物理':(BUSINESS,'备份与物理表差异')
}


def finish_info(report):
    for item in report.pop('questions',[]):
        n=item.get('number')
        label=FIELDS.get(n) or next((v for k,v in OTHER.items() if item['q'].startswith(k)),None)
        if not label:continue
        group,title=label
        value=str(item['a'])
        if n==52:value+='%'
        if n==46:
            ver=re.search(r'\b\d+\.\d+\.\d+\.RELEASE\b',item['method'])
            if ver:value=ver[0]
        if n==36:value+=' 个链接'
        existing=report.get('basicInfo',[])
        if n in (1,2) and any(x['title']==title for x in existing):continue
        if n in (8,38) and any(x['group']==PORTS and x['path']==item['path'] and x['value']==value for x in existing):continue
        method=item['method']
        status=item.get('status','文件统计')
        if n==4:status='历史日志'
        if n==37:status='启动日志'
        if n in (8,38,45):status='配置'
        if title=='工作台 HTTP 服务':
            status='源码声明'
            endpoint=value.split(' · ')
            if len(endpoint)==3:
                value=endpoint[-1]
                add(report,WORK,'分享路径格式',endpoint[1],item['path'],method,status)
        add(report,group,title,value,item['path'],method,status,item.get('sensitive',False))
    for item in report.get('items',[]):
        if item.get('kind')=='框架' and item.get('title')=='ThinkPHP' and item.get('value','')[:1].isdigit():
            add(report,SITE,'ThinkPHP 版本',item['value'],item['path'],item['basis'],'源码声明')
    for db in report.get('databases',[]):
        if db['engine'] in ('MyISAM','InnoDB') and db['tables']:
            add(report,BUSINESS,db['name']+' · '+db['engine'],str(len(db['tables']))+' 张表',
                db['path'],db['note'],'目录统计')
        counted=[t for t in db['tables'] if isinstance(t.get('rows'),int)]
        if counted and db['name']!='workbench.db':
            if db['engine'].startswith('PostgreSQL'):
                rows=[t['name']+' 约 '+format(t['rows'],',') for t in counted
                      if t['name'] in ('projects','users','events','namespaces','issues')]
                if rows:add(report,BUSINESS,'PostgreSQL 业务表','、'.join(rows),db['path'],db['note'],'物理页估算')
            else:
                best=max(counted,key=lambda t:t['rows'])
                kind=' · '+db['engine'] if db['engine'] in ('MyISAM','InnoDB') else ''
                label='最多记录的表' if len(counted)==len(db['tables']) else '已统计表中记录最多'
                add(report,BUSINESS,db['name']+kind+' · '+label,best['name']+' · '+format(best['rows'],',')+' 条',
                    best.get('path') or db['path'],'仅比较已有计数的 '+str(len(counted))+' 张表。'+(db.get('note') or ''),'文件统计')
        if db['name']=='workbench.db':
            for table in db['tables']:
                title={'runs':'运行记录','shares':'分享记录','downloads':'下载请求'}.get(table['name'])
                if title and table.get('rows') is not None:
                    add(report,WORK,title,str(table['rows'])+' 条',db['path'],table.get('note') or db['note'],'文件统计')
    for c in report.get('containers',[]):
        match=re.fullmatch(r'(?:[\w.:-]+/)?jumpserver/core:v?([0-9]+\.[0-9]+\.[0-9]+(?:[-.][\w.-]+)?)', c.get('image',''))
        if match:
            add(report,SITE,'JumpServer 核心镜像版本',match[1],c['path'],
                'Docker 的 core 镜像标签为 '+c['image']+'。该标签不证明当前运行状态。','镜像标签')
        if c['ports']:
            path=' ↔ '.join(filter(None,[c.get('hostPath'),c['path']]))
            add(report,PORTS,c['name']+' · Docker 映射','、'.join(c['ports']),path,
                '从 Docker 配置读取固定映射。主机端口 → 容器端口，未验证实际监听。','配置快照')
    report.setdefault('basicInfo',[]).sort(key=lambda x:ORDER.index(x['group']))
