"""Bounded Docker snapshot metadata for containers already found over SFTP."""
from datetime import datetime, timedelta, timezone
import ipaddress
import json
import posixpath
import re

from visibility import HIDDEN, visible_value

_CONFIG = re.compile(r'/(?:var/lib/docker/|docker/)?containers/([A-Za-z0-9_-]{1,128})/config\.v2\.json')
_NAME = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}')
_IMAGE = re.compile(r'[A-Za-z0-9_\[][\w.:\[\]/-]{0,300}(?:@sha256:[0-9A-Fa-f]{64})?', re.ASCII)
_PORT = re.compile(r'([0-9]{1,5})/(tcp|udp|sctp)')
_PRIVATE = re.compile(
    r'(?i)(?:^|[/_.-])(?:secrets?|private[-_]?keys?|credentials?|tokens?|passwords?|passwd|'
    r'authorized_keys|id_(?:rsa|ed25519|ecdsa)|ssh|aws|kube|env|keyrings?|keystores?|'
    r'api[-_]?keys?|cookies?|sessions?)(?:$|[/_.-])|'
    r'\.(?:pem|key|p12|pfx|jks|kdbx)$|/\.docker/config\.json$')
_TZ = timezone(timedelta(hours=8))
_MAX_FILE = 256 * 1024
_MAX_TOTAL = 2 * 1024 * 1024
_KEYS = frozenset((
    'Name', 'Config', 'Image', 'Labels', 'com.docker.compose.project', 'com.docker.stack.namespace',
    'State', 'Running', 'Paused', 'Restarting', 'Dead', 'RemovalInProgress', 'Status',
    'StartedAt', 'FinishedAt', 'MountPoints', 'Source', 'Destination', 'RW', 'ReadOnly',
    'Target', 'Type', 'Mounts', 'Binds', 'NetworkMode', 'PortBindings', 'HostIp', 'HostPort',
    'NetworkSettings', 'Ports',
))


def _dict(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    return value if isinstance(value, list) else []


def _project(pairs):
    # Discard all environment, command, authentication and arbitrary label fields.
    return {key: value for key, value in pairs if key in _KEYS or
            (len(key) <= 400 and (key.startswith('/') or _PORT.fullmatch(key)))}


def _read(tree, path, budget):
    if not getattr(tree, 'allowed', lambda p: True)(path):
        return {}
    try:
        if not tree.exists(path):
            return {}
        size = tree.size(path)
        left = getattr(tree, 'limit', 1 << 40) - getattr(tree, 'bytes', 0)
        if not 0 < size <= min(_MAX_FILE, budget[0], left, getattr(tree, 'maxfile', _MAX_FILE)):
            return {}
        budget[0] -= size
        raw = tree.read(path, size)
        if len(raw) == size:
            return _dict(json.loads(raw, object_pairs_hook=_project))
    except (OSError, ValueError, TypeError, RecursionError):
        pass
    return {}


def _clean(value, pattern=_NAME):
    if not isinstance(value, str) or not pattern.fullmatch(value) or _PRIVATE.search(value) or '://' in value:
        return ''
    shown = visible_value('container', value)
    return value if shown == value and shown != HIDDEN else ''


def _purpose(image, name):
    product = image.split('@')[0].rsplit('/', 1)[-1].split(':')[0].lower()
    if product in ('nginx', 'openresty', 'httpd', 'apache', 'caddy'):
        return '管理端 Web 服务' if re.search(r'(?i)(?:^|[-_.])admin(?:$|[-_.])', name) else 'Web 服务与反向代理'
    purposes = {
        'mysql': 'MySQL 数据库', 'mariadb': 'MariaDB 数据库', 'postgres': 'PostgreSQL 数据库',
        'postgresql': 'PostgreSQL 数据库', 'mongo': 'MongoDB 文档数据库', 'mongodb': 'MongoDB 文档数据库',
        'redis': '缓存与键值存储', 'valkey': '缓存与键值存储', 'memcached': '内存缓存',
        'elasticsearch': '全文检索与索引', 'opensearch': '全文检索与索引', 'kibana': '检索可视化',
        'minio': '对象存储', 'rabbitmq': '消息队列', 'kafka': '消息流服务',
        'gitlab-ce': 'GitLab 代码托管', 'gitlab-ee': 'GitLab 代码托管',
        'grafana': '监控看板', 'prometheus': '指标监控', 'traefik': '反向代理',
    }
    return purposes.get(product, '用途未确认')


def _time(value):
    if not isinstance(value, str) or not re.fullmatch(
            r'[0-9]{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?(?:Z|[+-]\d\d:\d\d)', value):
        return ''
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if dt.year > 1:
            return dt.astimezone(_TZ).strftime('%Y-%m-%d %H:%M:%S UTC+8')
    except (ValueError, OverflowError):
        pass
    return ''


def _state(state, started, finished):
    names = {'paused': '已暂停', 'running': '运行中', 'restarting': '重启中',
             'dead': '异常终止', 'exited': '已停止', 'created': '已创建', 'removing': '移除中'}
    label = names.get(str(state.get('Status', '')).lower(), '状态未知')
    for key, kind in (('Dead', 'dead'), ('RemovalInProgress', 'removing'), ('Restarting', 'restarting'),
                      ('Paused', 'paused'), ('Running', 'running')):
        if state.get(key) is True:
            label = names[kind]
            break
    else:
        if state.get('Running') is False and label in ('状态未知', '运行中'):
            label = '已停止' if started or finished else '未运行'
    return label + '（配置快照）'


def _ports(configured, runtime):
    result = []
    keys = [k for k in configured.keys() | runtime.keys()
            if (m := _PORT.fullmatch(k)) and 0 < int(m[1]) <= 65535]
    for key in sorted(keys, key=lambda k: (int(k.split('/')[0]), k))[:128]:
        for mapping in (configured, runtime):
            found = []
            for row in _list(mapping.get(key))[:32]:
                port = str(_dict(row).get('HostPort', ''))
                ip = _dict(row).get('HostIp', '')
                if not re.fullmatch(r'[0-9]{1,5}', port) or not 0 < int(port) <= 65535:
                    continue
                if not isinstance(ip, str) or '%' in ip:
                    continue
                prefix = ''
                if ip:
                    try:
                        parsed = ipaddress.ip_address(ip)
                    except ValueError:
                        continue
                    if not parsed.is_unspecified:
                        prefix = f'[{parsed}]:' if parsed.version == 6 else f'{parsed}:'
                found.append(f'{prefix}{int(port)} → {key}')
            if found:
                result.extend(dict.fromkeys(found))
                break
        if len(result) >= 128:
            break
    return result[:128]


_PATH = re.compile(r'/[\w .+@/-]{0,399}')


def _mounts(cfg, host):
    result = {}

    def add(source, dest, writable):
        if len(result) >= 64:
            return
        src = _clean(source, _PATH) or _clean(source)
        dst = _clean(dest, _PATH)
        if not src or not dst or '..' in src.split('/') or '..' in dst.split('/'):
            return
        dst = posixpath.normpath(dst)
        if src.startswith('/'):
            src = posixpath.normpath(src)
        mode = '（读写）' if writable is True else '（只读）' if writable is False else ''
        result.setdefault(dst, f'{src} → {dst}{mode}')

    for dest, raw in list(_dict(cfg.get('MountPoints')).items())[:128]:
        node = _dict(raw)
        add(node.get('Source') or node.get('Name'), node.get('Destination') or dest, node.get('RW'))
    for raw in _list(host.get('Mounts'))[:128]:
        node = _dict(raw)
        add(node.get('Source'), node.get('Target'), node.get('ReadOnly') is not True)
    for bind in _list(host.get('Binds'))[:128]:
        if not isinstance(bind, str) or len(bind) > 900:
            continue
        parts = bind.split(':')
        if len(parts) in (2, 3):
            add(parts[0], parts[1], len(parts) == 2 or 'ro' not in parts[2].split(','))
    return list(result.values())


def enrich_containers(tree, report):
    """Read config snapshots of already recognized containers within the selected scope."""
    out = report['containers'] = []
    seen = set()
    budget = [_MAX_TOTAL]
    for item in report.get('items', [])[:1000]:
        if len(seen) >= 128 or not budget[0]:
            break
        p = _dict(item).get('path')
        if not isinstance(p, str) or item.get('kind') != '容器':
            continue
        match = _CONFIG.fullmatch(p)
        if not match or p in seen or not getattr(tree, 'allowed', lambda path: True)(p):
            continue
        seen.add(p)
        cfg = _read(tree, p, budget)
        if not cfg:
            continue
        host_path = posixpath.join(posixpath.dirname(p), 'hostconfig.json')
        host = _read(tree, host_path, budget)
        config = _dict(cfg.get('Config'))
        state = _dict(cfg.get('State'))
        labels = _dict(config.get('Labels'))
        name = cfg.get('Name')
        name = _clean(name.lstrip('/') if isinstance(name, str) else '') or _clean(item.get('title')) or match[1][:12]
        image = _clean(config.get('Image'), _IMAGE) or _clean(item.get('value'), _IMAGE)
        started, finished = _time(state.get('StartedAt')), _time(state.get('FinishedAt'))
        network = _clean(host.get('NetworkMode'), re.compile(r'(?:container:)?[a-zA-Z0-9_.-]{1,128}'))
        project = _clean(labels.get('com.docker.compose.project')) or _clean(labels.get('com.docker.stack.namespace'))
        out.append(dict(name=name, image=image, purpose=_purpose(image, name),
                        state=_state(state, started, finished),
                        ports=_ports(_dict(host.get('PortBindings')), _dict(_dict(cfg.get('NetworkSettings')).get('Ports'))),
                        mounts=_mounts(cfg, host), network=network, started=started, finished=finished,
                        project=project, path=p, hostPath=host_path if host else ''))
    return report

def scoped_containers(reader):
    """Limit a direct SFTP selection to Docker metadata in that exact folder."""
    tree = reader.t
    scope = tree.scope
    root = next((base for base in ('/var/lib/docker/containers', '/docker/containers')
                 if scope == base or scope.startswith(base + '/')), None)
    if not root:
        return False
    if scope == root:
        paths = [p + '/config.v2.json' for p in tree.dirs(root)][:128]
    elif posixpath.dirname(scope) == root and tree.isdir(scope):
        paths = [scope + '/config.v2.json']
    elif _CONFIG.fullmatch(scope):
        paths = [scope]
    else:
        return False
    batch = {'items': [dict(kind='容器', path=p) for p in paths]}
    containers = enrich_containers(tree, batch)['containers']
    reader.r['containers'] = containers
    reader.r['checked'] += len(paths)
    for c in containers:
        reader.hint('容器', c['name'], c['image'] or '镜像未确认', c['path'],
                    'Docker 配置快照，仅处理所选范围内的容器元数据。')
    if len(containers) < len(paths):
        reader.warn('容器配置', '部分配置缺失、超出限制或无法完整解析。')
    return True
