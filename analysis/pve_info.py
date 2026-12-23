"""Read Proxmox VE inventory within an authenticated SFTP tree.

Only inspect known configuration paths, the task index and backup filenames.
VM disk images, backup contents, cloud-init data and pmxcfs private files are
out of scope. A configured guest is not evidence the guest was running.
"""
from collections import defaultdict
from datetime import datetime
import ipaddress
import json
import posixpath as pp
import re

from server_info import CHINA, add
from pve_catalog import DB, read_catalog

GROUP = 'PVE 虚拟化'
PVE = '/etc/pve'
MEMBERS = PVE + '/.members'
INDEX = PVE + '/.vmlist'
NODES = PVE + '/nodes'
STORAGE = PVE + '/storage.cfg'
ACL = PVE + '/user.cfg'
COROSYNC = PVE + '/corosync.conf'
NET = '/etc/network/interfaces'
TASKS = '/var/log/pve/tasks/index'
DUMP = '/var/lib/vz/dump'
IMAGES = '/var/lib/vz/images'
ISO = '/var/lib/vz/template/iso'
HISTORY = '/var/lib/rrdcached/db/pve2-vm'
VERSION = '/usr/share/perl5/PVE/pvecfg.pm'
ISSUE = '/etc/issue'
LABEL = r'[A-Za-z0-9_][A-Za-z0-9._-]{0,126}'
VMID = r'[1-9][0-9]{2,8}'
GUEST = re.compile(fr'/etc/pve/(?:nodes/({LABEL})/)?(qemu-server|lxc)/({VMID})\.conf')
KINDS = {'qemu': 'QEMU', 'lxc': 'LXC'}
CATEGORIES = {'qemu-server': 'qemu', 'lxc': 'lxc'}
DISK = re.compile(r'(?:(?:scsi|ide|virtio|sata|efidisk|tpmstate|unused|mp)\d{1,3}|rootfs)')
NIC = re.compile(r'(?:net|ipconfig)\d{1,3}')
BACKUP = re.compile(fr'vzdump-(qemu|lxc)-({VMID})-(\d{{4}}_\d{{2}}_\d{{2}}-\d{{2}}_\d{{2}}_\d{{2}})\.(vma|tar)(?:\.(?:zst|lzo|gz))?')
TASK = re.compile(
    fr'^UPID:({LABEL}):[0-9a-fA-F]{{8}}:[0-9a-fA-F]{{8,9}}:([0-9a-fA-F]{{8}}):'
    r'([a-z0-9_-]+):([^:\s/]{0,512}):[^:\s/]+:(?:[ \t]+([0-9a-fA-F]{8})(?:[ \t]+(\S.*))?)?$'
)
ACTIONS = {
    'qmdestroy': '删除虚拟机', 'vzdestroy': '删除容器', 'download': '下载',
    'download-url': '下载', 'vzdump': '备份', 'qmrestore': '恢复虚拟机',
    'vzrestore': '恢复容器', 'qmsnapshot': '虚拟机快照', 'vzsnapshot': '容器快照',
    'qmclone': '克隆虚拟机', 'qmcreate': '创建虚拟机', 'vzcreate': '创建容器',
    'qmigrate': '迁移虚拟机', 'vzmigrate': '迁移容器',
    'qmstart': '启动虚拟机', 'qmshutdown': '关闭虚拟机', 'qmstop': '停止虚拟机',
    'qmreboot': '重启虚拟机', 'qmreset': '重置虚拟机电源', 'qmconfig': '变更虚拟机配置',
    'vzstart': '启动容器', 'vzshutdown': '关闭容器', 'vzstop': '停止容器',
}


def _label(value):
    return value if isinstance(value, str) and re.fullmatch(LABEL, value) else ''


def _ip(value):
    try:
        return str(ipaddress.ip_address(value)) if isinstance(value, str) and '%' not in value else ''
    except ValueError:
        return ''


def _time(stamp):
    if 946684800 <= stamp <= 4294967295:
        return datetime.fromtimestamp(stamp, CHINA).strftime('%Y-%m-%d %H:%M:%S UTC+8')
    return ''


def _props(value):
    return dict(item.split('=', 1) for item in value.split(',') if '=' in item)


def _parts(*values):
    return ' · '.join(str(x) for x in values if x)


def _disk(key, value):
    data = _props(value)
    volume = data.get('file') or data.get('volume') or value.partition(',')[0]
    if volume == 'none' or not re.fullmatch(r'(?:[a-zA-Z0-9._-]+:)?[a-zA-Z0-9./_+-]{1,256}', volume):
        return ''
    if '..' in volume.split('/'):
        return ''
    size = data.get('size', '')
    if re.fullmatch(r'\d{1,12}(?:\.\d{1,3})?[KMGTPE]?', size):
        volume += ' (' + size + ')'
    return key + ' ' + volume


def _nic(key, value):
    data = _props(value)
    fields = [_label(data.get('bridge'))]
    mac = next((v for k, v in data.items() if k in ('virtio', 'hwaddr', 'e1000', 'e1000-82540em',
                'e1000-82544gc', 'e1000-82545em', 'rtl8139', 'vmxnet3', 'macaddr')
                and re.fullmatch(r'(?:[A-Fa-f0-9]{2}:){5}[A-Fa-f0-9]{2}', v)), '')
    fields.append(mac)
    if data.get('tag', '').isdigit() and len(data['tag']) <= 4:
        fields.append('VLAN ' + data['tag'])
    for family in ('ip', 'ip6'):
        addr = data.get(family)
        if addr in ('dhcp', 'auto'):
            fields.append(family + '=' + addr)
        elif addr and '%' not in addr:
            try:
                fields.append(str(ipaddress.ip_interface(addr)) if '/' in addr else _ip(addr))
            except ValueError:
                continue
    value = ' '.join(filter(None, fields))
    return key + ' ' + value if value else ''


def _guest(text, kind):
    """Only use the current section for the guest; snapshots have their own config."""
    fields, snapshots = {}, {}
    section = ''
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('['):
            section = line[1:-1].strip() if line.endswith(']') else '-'
            section = section or '-'
            if section not in ('PENDING', 'special:cloudinit') and _label(section):
                snapshots[section] = ''
            continue
        key, sep, val = line.partition(':')
        if not sep or not key or key.startswith('#'):
            continue
        key, val = key.strip(), val.strip()
        if not section and (key in ('name', 'hostname', 'ostype', 'sockets', 'cores', 'memory', 'swap',
                                    'template', 'onboot', 'smbios1') or DISK.fullmatch(key) or NIC.fullmatch(key)):
            fields[key] = val
        elif section in snapshots and key == 'snaptime' and re.fullmatch(r'\d{9,10}', val):
            snapshots[section] = _time(int(val))
    name = _label(fields.get('name' if kind == 'qemu' else 'hostname'))
    summary = [name, _label(fields.get('ostype'))]
    for k, unit in [('sockets', '插槽'), ('cores', '核'), ('memory', 'MiB 内存'), ('swap', 'MiB 交换空间')]:
        n = fields.get(k, '')
        if k == 'memory':
            n = n.partition(',')[0].removeprefix('current=')
        if re.fullmatch(r'\d{1,10}', n):
            summary.append(n + ' ' + unit)
    if fields.get('template') == '1':
        summary.append('模板')
    if fields.get('onboot') in ('1', 'yes', 'true'):
        summary.append('开机启动')
    uuid = _props(fields.get('smbios1', '')).get('uuid', '')
    if re.fullmatch(r'[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}', uuid):
        summary.append('SMBIOS UUID ' + uuid)
    for key, val in fields.items():
        if DISK.fullmatch(key):
            summary.append(_disk(key, val))
        elif NIC.fullmatch(key):
            summary.append(_nic(key, val))
    return _parts(*summary), snapshots


class Inventory:
    def __init__(self, reader):
        self.reader, self.t = reader, reader.t
        self.marker = self.t.scope
        self.budget = (12 if reader.deep else 4) * 1024**2
        self.count = 0
        self.limited = False
        self.missing = set()
        self.saved = {}

    def fact(self, title, value, path, basis, status='配置'):
        if self.count >= 160:
            self.limited = True
            return
        if value:
            if len(value) > 2048:
                value = value[:2044] + '…'
                self.limited = True
            add(self.reader.r, GROUP, title, value, path, basis, status)
            self.count += 1

    def text(self, path, cap=128 * 1024):
        t = self.t
        if not t.allowed(path) or not t.exists(path) or t.isdir(path):
            return ''
        try:
            size = t.size(path)
            if size <= 0:
                return ''
            if size > min(cap, self.budget, t.maxfile, t.limit - t.bytes):
                self.missing.add(path)
                return ''
            self.budget -= size
            data = t.read(path, size)
            if len(data) == size:
                self.reader.r['checked'] += 1
                return data.decode('utf-8-sig', 'replace')
        except (OSError, ValueError):
            pass
        self.missing.add(path)
        return ''

    def mapping(self, path):
        try:
            raw = self.text(path, 512 * 1024)
            if raw:
                data = json.loads(raw)
                if isinstance(data, dict):
                    return data
                self.missing.add(path)
        except (ValueError, RecursionError):
            self.missing.add(path)
        return {}

    def platform(self, issue):
        path = VERSION
        raw = self.text(path)
        match = re.search(r"""(?m)^[ \t]*sub version\s*\{\s*return\s+['"](\d+\.\d+[0-9a-zA-Z.+~-]{0,32})['"]""", raw)
        version = match[1] if match else ''
        if not version:
            path = '/var/lib/dpkg/status'
            for record in self.text(path, 4 * 1024**2).replace('\r', '').split('\n\n'):
                if not record.startswith('Package: pve-manager\n') or 'Status: install ok installed' not in record.splitlines():
                    continue
                ver = re.search(r'(?m)^Version:\s*([0-9][0-9a-zA-Z.:+~-]{0,47})$', record)
                if ver:
                    version = ver[1]
                    break
        if version:
            self.fact('PVE 版本', version, path, 'pve-manager 软件包的版本声明。')
        for url in re.finditer(r'https?://([A-Za-z0-9.-]{1,253}|\[[0-9A-Fa-f:]{2,48}\]):([0-9]{1,5})(?=[/\s]|$)', issue):
            host = url[1]
            if 1 <= int(url[2]) <= 65535 and (_ip(host.strip('[]')) or _label(host)):
                self.fact('管理地址', url[0], ISSUE, '登录横幅中的管理入口，未验证可达性。')
                break
        source = path if version else (ISSUE if 'proxmox' in issue.lower() else self.marker)
        if not self.reader.scoped:
            self.reader.hint('组件', 'Proxmox VE', version or '部署记录', source,
                             '按 PVE 管理软件包、配置目录或登录横幅识别，未核验服务状态。', '明确' if version else '线索')

    def cluster(self):
        data = self.mapping(MEMBERS)
        self.fact('本机节点', _label(data.get('nodename')), MEMBERS, 'pmxcfs 记录的当前节点。', '配置快照')
        cluster = data.get('cluster')
        if isinstance(cluster, dict) and _label(cluster.get('name')):
            total = cluster.get('nodes')
            quorum = cluster.get('quorate')
            self.fact('集群', _parts(cluster['name'], f'{total} 个节点' if type(total) is int and 0 < total <= 10000 else '',
                '已达到法定票数' if quorum == 1 else '未达到法定票数' if quorum == 0 else ''),
                MEMBERS, 'pmxcfs 集群成员及 quorate 字段。', '配置快照')
        nodes = data.get('nodelist')
        if isinstance(nodes, dict):
            for name, info in nodes.items():
                if not _label(name) or not isinstance(info, dict):
                    continue
                status = info.get('online')
                self.fact('节点 ' + name, _parts(_ip(info.get('ip')), '在线' if status == 1 else '离线' if status == 0 else ''),
                          MEMBERS, 'pmxcfs 记录的节点地址和状态。', '配置快照')
        if not isinstance(cluster, dict) or not nodes:
            raw = self.text(COROSYNC)
            m = re.search(fr'(?m)^[ \t]*cluster_name:[ \t]*({LABEL})\s*$', raw)
            if m:
                self.fact('集群名称', m[1], COROSYNC, 'Corosync 集群声明。')
            for block in re.findall(r'(?m)^[ \t]*node\s*\{([^{}]*)\}', raw):
                info = dict(re.findall(r'(?m)^[ \t]*(name|ring0_addr):[ \t]*(\S+)', block))
                name = _label(info.get('name'))
                addr = _ip(info.get('ring0_addr')) or _label(info.get('ring0_addr'))
                if name:
                    self.fact('节点 ' + name, addr or name, COROSYNC, 'Corosync 声明的节点，在线状态未知。')

    def bridges(self):
        raw = self.text(NET)
        blocks = re.split(r'(?m)^[ \t]*(?:iface|auto|allow-hotplug|source|source-directory)\s+', raw)
        for block in blocks[1:]:
            lines = block.splitlines()
            name = re.fullmatch(r'(vmbr[\w.-]{1,32})\s+inet6?\s+(\w+)\s*(?:#.*)?', lines[0]) if lines else None
            if not name:
                continue
            pairs = [row.partition('#')[0].strip().split(None, 1) for row in lines[1:]]
            props = dict(pair for pair in pairs if len(pair) == 2)
            fields = []
            for pair in pairs:
                if len(pair) != 2 or pair[0] != 'address' or '%' in pair[1]:
                    continue
                addr = pair[1]
                if '/' not in addr and props.get('netmask'):
                    addr += '/' + props['netmask']
                try:
                    if '/' in addr:
                        network = ipaddress.ip_interface(addr)
                        fields += [str(network), '网段 ' + str(network.network)]
                    elif _ip(addr):
                        fields.append(_ip(addr))
                except ValueError:
                    continue
            gateway = _ip(props.get('gateway'))
            ports = props.get('bridge-ports', props.get('bridge_ports', ''))
            if gateway:
                fields.append('网关 ' + gateway)
            if len(ports) <= 240 and re.fullmatch(r'[\w.-]+(?:\s+[\w.-]+)*', ports):
                fields.append('桥接 ' + ports)
            self.fact('网桥 ' + name[1], _parts(name[2], *fields), NET,
                      '按 address 的前缀长度或 netmask 换算 CIDR，未检测连通性。')

    def storage(self):
        path = DB if STORAGE in self.saved else STORAGE
        raw = self.saved[STORAGE][0] if path == DB else self.text(STORAGE)
        sections = re.split(fr'(?m)^([a-z0-9_-]+):[ \t]+({LABEL})[ \t]*\r?$', raw)
        for kind, name, block in zip(sections[1::3], sections[2::3], sections[3::3]):
            fields = [kind]
            for k, value in re.findall(r'(?m)^[ \t]+(path|pool|vgname|thinpool|content|nodes|shared|disable|datastore)\s+([-\w.,/+]{1,256})[ \t]*\r?$', block):
                if '..' not in value.split('/'):
                    fields.append(k + ' ' + value)
            self.fact('存储 ' + name, _parts(*fields), path, '从 storage.cfg 读取存储池类型和配置，未挂载卷或读取虚拟磁盘。',
                      '配置快照' if path == DB else '配置')

    def acl(self):
        direct = defaultdict(set)
        blocked = defaultdict(set)
        for line in self.text(ACL, 512 * 1024).splitlines():
            match = re.fullmatch(fr'acl:[01]:/vms/({VMID}):([^:]+):([A-Za-z0-9_,.-]+):?', line)
            if not match:
                continue
            dest = blocked if 'NoAccess' in match[3].split(',') else direct
            for principal in match[2].split(','):
                if re.fullmatch(r'[^!@\s]+@[\w.-]+', principal):
                    dest[match[1]].add(principal)
        for vmid in sorted(direct.keys() | blocked.keys(), key=int):
            self.fact(f'VM {vmid} 直接授权', f'{len(direct[vmid] - blocked[vmid])} 个用户', ACL,
                      '按 /vms/' + vmid + ' 直接绑定的用户去重，排除 NoAccess、组、令牌和继承项。未核实有效权限。', '文件统计')

    def tasks(self):
        records = {}
        times = {}
        for path in (TASKS, TASKS + '.1'):
            for i, line in enumerate(self.text(path, 2 * 1024**2).splitlines()):
                if i % 512 == 0:
                    self.t.check()
                if len(line) > 4096:
                    continue
                match = TASK.fullmatch(line)
                if not match:
                    continue
                node, start, action, target, end, status = match.groups()
                start = int(start, 16)
                if not _time(start):
                    continue
                record_id = tuple(line.split(':', 7)[:7])
                times.setdefault(record_id, (start, path))
                if action not in ACTIONS:
                    continue
                end = int(end, 16) if end else 0
                target = _label(target) if action in ('download', 'download-url') else (
                    target if re.fullmatch(VMID, target) else '')
                state = '成功' if status == 'OK' else '有警告' if (status or '').startswith('WARNINGS:') else '未确认成功'
                records.setdefault(record_id, (start, end, node, action, target, state, path))
        if times:
            earliest, latest = min(times.values())[0], max(times.values())[0]
            self.fact('任务索引', f'{len(times)} 条 · {_time(earliest)} 至 {_time(latest)}',
                      '、'.join(sorted({p for _, p in times.values()})),
                      '按可读索引中 UPID 的节点、进程、时间、类型和对象去重。时间取任务开始时间，包含未确认成功的任务。', '历史日志')
        # Give each kind of task its own recent records even on busy nodes.
        by_action = defaultdict(list)
        for row in sorted(records.values(), reverse=True):
            by_action[row[3]].append(row)
        for action, events in by_action.items():
            limit = 12 if action in ('qmdestroy', 'vzdestroy', 'qmcreate', 'vzcreate') else 4
            for start, end, node, _, target, state, path in events[:limit]:
                self.fact(ACTIONS[action] + (' ' + target if target else ''),
                          _parts(node, '开始 ' + _time(start), '结束 ' + _time(end) if end >= start else '', state),
                          path, f'UPID 类型 {action}，起止时间按十六进制 Unix 秒换算。可见 {len(events)} 条，最多列出最近 {limit} 条。', '历史日志')

    def local_files(self):
        """Only directory entries and sizes; do not read guest disks, ISOs or RRD data."""
        t = self.t
        if t.allowed(HISTORY) and t.isdir(HISTORY):
            ids = sorted((pp.basename(p) for p in t.files(HISTORY) if re.fullmatch(VMID, pp.basename(p))), key=int)
            if ids:
                self.fact('历史监控 VMID', f'{len(ids)} 个 · ' + '、'.join(ids[:48]) + ('…' if len(ids) > 48 else ''),
                          HISTORY, '按 RRD 统计文件名去重，可能包含已删除或迁移的来宾。', '历史日志')
        if t.allowed(ISO) and t.isdir(ISO):
            paths = sorted(p for p in t.files(ISO) if re.fullmatch(r'[a-zA-Z0-9_.+-]{1,180}\.iso', pp.basename(p), re.I))
            for p in paths[:16]:
                self.fact('ISO 安装介质', pp.basename(p) + f' · {t.size(p):,} 字节', p,
                          '按本地安装介质文件名识别，不代表来宾实际安装了该系统。', '文件统计')
            self.limited |= len(paths) > 16
        if t.allowed(IMAGES) and t.isdir(IMAGES):
            dirs = sorted(p for p in t.dirs(IMAGES) if re.fullmatch(VMID, pp.basename(p)))
        elif pp.dirname(t.scope) == IMAGES and re.fullmatch(VMID, pp.basename(t.scope)) and t.isdir(t.scope):
            dirs = [t.scope]
        else:
            return
        limit = 48 if self.reader.deep else 12
        self.limited |= len(dirs) > limit
        for folder in dirs[:limit]:
            vmid = pp.basename(folder)
            for path in t.files(folder):
                name = pp.basename(path)
                if re.fullmatch(fr'(?:vm|base)-{vmid}-disk-\d{{1,4}}\.(?:qcow2|vmdk|raw)', name):
                    self.fact('本地磁盘 ' + vmid, f'{name} · {t.size(path):,} 字节', path,
                              '只统计宿主上的文件长度，不表示虚拟容量、实际占用或挂载状态。', '文件统计')

    def backups(self):
        t = self.t
        files = []
        if t.allowed(DUMP) and t.isdir(DUMP):
            paths = t.files(DUMP)
        elif pp.dirname(t.scope) == DUMP and t.exists(t.scope) and not t.isdir(t.scope):
            paths = [t.scope]
        else:
            return
        for path in paths:
            m = BACKUP.fullmatch(pp.basename(path))
            if not m:
                continue
            kind, vmid, stamp, ext = m.groups()
            if (kind, ext) not in (('qemu', 'vma'), ('lxc', 'tar')):
                continue
            try:
                date = datetime.strptime(stamp, '%Y_%m_%d-%H_%M_%S')
            except ValueError:
                continue
            files.append((date, kind, vmid, path))
        if files:
            for date, kind, vmid, path in sorted(files, reverse=True)[:12]:
                value = f"{date:%Y-%m-%d %H:%M:%S}（文件名时间，时区未知） · {t.size(path):,} 字节"
                self.fact(f'{KINDS[kind]} {vmid} 备份', value, path,
                          f'识别到 {len(files)} 个 vzdump 备份文件，最多显示最近 12 个。仅核对文件名及大小。', '文件统计')

    def guest_paths(self):
        """Never derive file paths from text inside a config or follow local/ aliases."""
        t = self.t
        if GUEST.fullmatch(t.scope):
            if t.exists(t.scope) and not t.isdir(t.scope):
                yield t.scope
            return
        if t.allowed(NODES) and t.isdir(NODES):
            nodes = sorted(p for p in t.dirs(NODES) if _label(pp.basename(p)))
            limit = 64 if self.reader.deep else 16
            if len(nodes) > limit:
                self.limited = True
            roots = nodes[:limit]
        elif t.scope.startswith(NODES + '/'):
            node = t.scope[len(NODES) + 1:].split('/')[0]
            roots = [NODES + '/' + node] if _label(node) else []
        else:
            roots = []
        # Some exported trees contain actual directories instead of symlinks.
        for root in roots or [PVE]:
            for kind in CATEGORIES:
                folder = root + '/' + kind
                if t.allowed(folder) and t.isdir(folder):
                    for path in sorted(t.files(folder)):
                        if GUEST.fullmatch(path):
                            yield path

    def guests(self):
        catalog = self.mapping(INDEX)
        ids = catalog.get('ids', {})
        visible = {}
        if isinstance(ids, dict):
            for vmid, record in ids.items():
                if not re.fullmatch(VMID, vmid) or not isinstance(record, dict):
                    continue
                kind, node = _label(record.get('type')), _label(record.get('node'))
                if kind in KINDS and node:
                    visible[(kind, vmid)] = (node, INDEX)
        sources = {INDEX} if visible or 'version' in catalog else set()
        for path in self.guest_paths():
            node, category, vmid = GUEST.fullmatch(path).groups()
            key = CATEGORIES[category], vmid
            if key in visible and visible[key][0] != node and node:
                self.reader.warn(path, '同一 VMID 有不同的节点记录，需核对迁移状态。')
            visible[key] = (node or '', path)
            sources.add(self.t.scope if self.t.scope.startswith(NODES + '/') or self.t.scope.startswith(PVE + '/' + category)
                        else NODES if node else pp.dirname(path))
        if not sources:
            if self.t.allowed(DB):
                try:
                    self.saved = read_catalog(self.t)
                except (ValueError, OSError, TypeError, OverflowError):
                    self.reader.warn('PVE', '持久化配置不完整、格式不支持或存在未合并的日志，已跳过。')
                if self.saved:
                    self.reader.r['checked'] += 1
                    self.fact('配置来源', 'pmxcfs 持久化配置', DB,
                              '当前范围未发现挂载的来宾清单，按 tree 表有效记录还原来宾与存储配置。未读取私有配置项。', '配置快照')
                for path in self.saved:
                    match = GUEST.fullmatch(path)
                    if match:
                        node, category, vmid = match.groups()
                        visible[CATEGORIES[category], vmid] = (node, path)
                        sources.add(DB)
            if not sources and self.t.scope in ('/', PVE, NODES):
                self.reader.warn('PVE', '未读到虚拟机清单或节点配置，无法确认数量。请核对 /etc/pve 挂载及读取权限。')
        if not sources:
            return
        for kind, title in [('qemu', 'QEMU 虚拟机'), ('lxc', 'LXC 容器')]:
            vmids = sorted((vmid for k, vmid in visible if k == kind), key=int)
            if not vmids and self.reader.scoped and self.t.scope not in (PVE, NODES, INDEX, DB):
                continue
            summary = f'{len(vmids)} 个'
            if vmids:
                summary += ' · VMID ' + '、'.join(vmids[:24]) + ('…' if len(vmids) > 24 else '')
            self.fact(title, summary, ' ↔ '.join(sorted(sources)),
                      '仅统计所选范围可见的配置和索引，按类型与 VMID 去重，含模板。未检查来宾运行状态。', '文件统计')
        limit = 96 if self.reader.deep else 32
        if len(visible) > limit:
            self.limited = True
        for kind, vmid in sorted(visible, key=lambda x: int(x[1]))[:limit]:
            node, path = visible[(kind, vmid)]
            origin = path
            if path in self.saved:
                raw, mtime = self.saved[path]
                origin = DB
            else:
                raw = self.text(path) if path != INDEX else ''
            details, snaps = _guest(raw, kind)
            title = KINDS[kind] + ' ' + vmid
            basis = '不将快照和待应用的修改计入当前配置。'
            if origin == DB:
                basis = _parts(path, '配置修改时间 ' + _time(mtime) if _time(mtime) else '', basis)
                if not raw:
                    self.missing.add(path)
            self.fact(title, _parts(node, details or '仅有配置索引或文件名'), origin,
                      basis, ('配置快照' if origin == DB else '配置') if raw else '待复核')
            if snaps:
                entries = [_parts(name, stamp) for name, stamp in list(snaps.items())[:20]]
                if len(snaps) > 20:
                    self.limited = True
                self.fact(title + ' 快照', f'{len(snaps)} 个 · ' + '、'.join(entries), origin,
                          '按配置中的快照段计数，snaptime 按 Unix 秒换算为 UTC+8，缺失时间只列名称。', '配置快照')

    def run(self, issue):
        self.platform(issue)
        self.cluster()
        self.bridges()
        self.guests()
        self.storage()
        self.tasks()
        self.acl()
        self.backups()
        self.local_files()
        if self.limited:
            self.reader.warn('PVE', '部分明细达到展示或目录上限，可在文件面板选中目标节点或配置单独分析。')
        if self.missing:
            self.reader.warn('PVE', f'{len(self.missing)} 个文件读取不完整、格式异常或超过限制，包括 ' + '、'.join(sorted(self.missing)[:3]))


def inspect_pve(reader):
    """Return True for a PVE-specific scope, skipping generic recursive inspection."""
    tree = reader.t
    scope = tree.scope
    if reader.scoped and not (scope == PVE or scope.startswith(PVE + '/') or
                              scope in (VERSION, NET, ISSUE, TASKS, TASKS + '.1', pp.dirname(TASKS), DUMP, DB, pp.dirname(DB), IMAGES, ISO, HISTORY)
                              or (pp.dirname(scope) == IMAGES and re.fullmatch(VMID, pp.basename(scope)))
                              or (pp.dirname(scope) == DUMP and BACKUP.fullmatch(pp.basename(scope)))):
        return False
    inv = Inventory(reader)
    if not reader.scoped:
        inv.marker = next((path for path in (PVE, VERSION, TASKS, DB) if tree.exists(path)), '')
        if not inv.marker:
            return False
        reader.phase('PVE 虚拟化与任务记录')
    issue = inv.text(ISSUE, 8192)
    inv.run(issue)
    return True
