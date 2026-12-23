"""BaoTa web exercise. Resolve answers from the filesystem, never visit the logged URLs."""
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import ipaddress
import posixpath as pp
import re
import sqlite3
import time

from case_operations import read_all, MIB
from visibility import visible_value

PANEL = '/www/server/panel'
DB = PANEL + '/data/default.db'
SITE = '/www/wwwroot/www.honglian7001.com'
CONF = PANEL + '/vhost/nginx/' + pp.basename(SITE) + '.conf'
LOG = '/www/wwwlogs/' + pp.basename(SITE) + '.log'
PHP = SITE + '/app/database.php'
WTMP = '/var/log/wtmp'


def panel_info(raw):
    if not raw.startswith(b'SQLite format 3\0'):
        return [], []
    with closing(sqlite3.connect(':memory:')) as db:
        db.deserialize(raw)
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        db.execute('PRAGMA temp_store=MEMORY')
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 256*1024)
        db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        deadline = time.monotonic() + 1
        db.set_progress_handler(lambda: int(time.monotonic() > deadline), 500)
        plain = {row[1] for row in db.execute('PRAGMA table_list') if row[0]=='main' and row[2]=='table'}
        def project(table, column):
            if table not in plain:
                return []
            results = db.execute(f'SELECT "{column}" FROM "{table}" LIMIT 3').fetchall()
            return [visible_value(column,v) for v, in results if isinstance(v,str) and re.fullmatch(r'[\w.@-]{1,64}',v)]
        return project('users','username'), project('databases','name')


def last_remote_root(raw):
    if len(raw) % 384:
        return
    records = []
    for p in range(0,len(raw),384):
        entry = raw[p:p+384]
        if entry[:2]!=b'\x07\0' or entry[44:76].split(b'\0')[0]!=b'root':
            continue
        try:
            host = ipaddress.ip_address(entry[76:332].split(b'\0')[0].decode('ascii'))
        except ValueError:
            continue
        ts = int.from_bytes(entry[340:344], 'little')
        if not host.is_loopback and 0 < ts < 2**31:
            records.append((ts, str(host)))
    return max(records, default=None)


def last_command(raw):
    # Do not emit arbitrary shell arguments, environment assignments or shell input.
    lines = raw.rstrip().splitlines()
    if lines and re.fullmatch(rb'(?:ifconfig|pwd|whoami|ls|date|history|last|exit|uname|uptime|id)',lines[-1].strip()):
        return lines[-1].strip().decode('ascii')


def enrich_web(tree, report):
    deep = report['mode'] == 'deep'
    def has(p):
        return tree.allowed(p) and tree.exists(p)
    if not (has(CONF) or has(PHP)):
        return
    def add(n, title, answer, path, method, status='已核实'):
        report['questions'].append(dict(q=f'Web {n} · {title}',a=str(answer),path=path,method=method,
            status=status,sensitive=n in (5,7,9,10,12)))
    def get(p, cap=256*1024):
        try:return read_all(tree,p,cap)
        except OSError:return b''
    def text(p,cap=256*1024):
        return get(p,cap).decode('utf-8','replace')
    release = '/etc/centos-release'
    os_data = text(release,4096).strip()
    if re.fullmatch(r'CentOS Linux release [\d.]+(?: \(\w+\))?',os_data):
        add(1,'操作系统版本',os_data,release,'读取发行版本声明。')
    dmesg='/var/log/dmesg'
    kernel = re.search(r'\bLinux version ([\w.+-]{2,96}) ',text(dmesg,2*MIB))
    if kernel:
        add(2,'内核版本',kernel[1],dmesg,'读取启动日志中的 Linux version，避免把多个已安装内核都当作启动内核。')
    history='/root/.bash_history'
    cmd = last_command(get(history, 512*1024)) if deep else None
    if cmd:
        add(3,'最后一条已保存的操作命令',cmd,history,'只核对 root 已落盘历史的最后一行，无法反映未退出会话。')
    logs=[]
    if has('/var/log'):
        logs=sorted((x for x in tree.files('/var/log') if re.fullmatch(r'/var/log/secure(?:-\d{8})?',x)),reverse=True)[:5]
        logs.sort(key=lambda x:x!='/var/log/secure')
    recent=last_remote_root(get(WTMP,4*MIB)) if deep else None
    listening,auth = {},''
    for path in logs:
        data=text(path,MIB)
        for port in re.findall(r'sshd\[\d+\]: Server listening on \S+ port (\d+)\.',data):
            if 0 < int(port) < 65536:listening[port]=path
        if recent and re.search(r'sshd\[\d+\]: Accepted \w+ for root from '+re.escape(recent[1])+r' port ',data):
            auth=path
    if len(listening)==1:
        add(4,'远程登录服务使用的端口',*next(iter(listening.items())),'以 sshd 实际监听记录为准，排除远端客户端的临时端口。')
    if recent:
        stamp=datetime.fromtimestamp(recent[0],timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
        add(5,'最后一条远程管理员登录记录的 IP',recent[1],WTMP+(' ↔ '+auth if auth else ''),
            '按 wtmp 的 USER_PROCESS 时间找出 root 最晚远程登录，时间为 '+stamp+'。'
            +('登录日志也存在该来源地址。' if auth else '')+'未给出独立案发截止时间。','待复核')
    if has(DB) and has(CONF):
        add(6,'网站部署使用的管理工具','宝塔面板',DB+' ↔ '+CONF,'面板数据库与虚拟主机文件的部署位置吻合。')
    try:
        users,names=panel_info(get(DB,4*MIB)) if deep else ([],[])
    except (sqlite3.Error, ValueError):
        users,names=[],[]
    if len(users)==1:
        add(7,'面板用户名',users[0],DB+' · users.username','在面板库的内存副本中只查询用户名列，得到唯一账号。')
    conf=text(CONF)
    ports=set(re.findall(r'(?m)^\s*listen\s+(\d+)\s*;',conf))
    domains=set(re.findall(r'(?m)^\s*server_name\s+([A-Za-z0-9.-]+)\s*;',conf))
    if len(ports)==1:
        panelport=text(PANEL+'/data/port.pl',64).strip()
        add(8,'网站对外服务端口',next(iter(ports)),CONF,'核对网站虚拟主机的 listen。'+
            ('面板另用 '+panelport+' 端口。' if re.fullmatch(r'\d{1,5}',panelport) else ''))
    if len(domains)==1:
        host=next(iter(domains))
        add(9,'网站域名',host,CONF,'读取该虚拟主机 server_name。')
        if not deep:return
        access=text(LOG,4*MIB)
        urls=Counter(re.findall(r'"(https?://'+re.escape(host)+r'(?::\d{1,5})?/admin/common/login\.shtml)"',access))
        controller=SITE+'/app/admin/controller/Common.php'
        if len(urls)==1 and re.search(r'"(?:GET|POST) /admin/common/login\.shtml HTTP/',access) and re.search(
                r'function\s+login\s*\(',text(controller),re.I):
            add(10,'网站后台登录地址',next(iter(urls)),LOG+' ↔ '+controller,
                '访问日志中的完整引用地址、实际请求路径和控制器 login 方法相互印证。未发起网络请求。')
    if not deep:return
    for name in names:
        if name not in (pp.basename(SITE).replace('.','_'),pp.basename(SITE).rsplit('.',1)[0].replace('.','_')):
            continue
        folder='/www/server/data/'+name
        if has(folder+'/app_admin.ibd') and has(folder+'/app_user.ibd'):
            if has('/www/server/mysql/bin/mysqld'):
                add(11,'网站数据库类型','MySQL · InnoDB',folder,'已安装 MySQL 服务端，站点数据目录中存在两张业务表的独立表空间。')
            add(12,'网站数据库名',name,DB+' · databases.name ↔ '+folder,
                '面板库名记录、域名对应关系及 app_admin 和 app_user 的表空间相互印证。')
    data=get(PHP,MIB)
    if data:
        add(14,'app/database.php 文件的 SHA-256',sha256(data).hexdigest(),PHP,
            f'按原始字节计算完整摘要，共 {len(data):,} 字节，未执行 PHP 或解析认证字段。')
    helper = SITE+'/app/admin/common.php'
    controller = SITE+'/app/admin/controller/Common.php'
    code = text(helper)
    login = text(controller)
    # Only count direct calls in a simple function. No literals or credential values leave the reader.
    clean = re.sub(r"""(?s)/\*.*?\*/|//[^\n]*|#[^\n]*|'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*" """.strip(), ' ', code)
    body = re.findall(r'\bfunction\s+password\s*\([^()]*\)\s*\{([^{}]*)\}',clean,re.I)
    if len(body)==1 and re.search(r'\bfunction\s+login\s*\(.*?\bpassword\s*\(',login,re.I|re.S):
        calls = len(re.findall(r'(?i)\bmd5\s*\(',body[0]))
        if calls:
            add(16,'后台登录处理函数包含几处 MD5 调用？',calls,helper+' ↔ '+controller,
                '核对登录控制器调用的处理函数，去除注释和字符串后统计直接调用位置。仅反映静态源码。')
