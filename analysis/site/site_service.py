"""An operator can start an existing web service on a confirmed working copy.

A service is bound to a site at analysis time. No raw commands, service
names, paths, container arguments, or addresses are accepted over IPC.
"""
import re
import threading
from dataclasses import dataclass


@dataclass(frozen=True)
class Service:
    name: str
    check: str
    start: str
    engine: str


def unit(name):
    systemctl = '/usr/bin/systemctl --system --no-ask-password '
    return Service(name, systemctl + 'is-active ' + name, systemctl + 'start ' + name, 'systemd')


NGINX = unit('nginx.service')
APACHE = unit('apache2.service')
HTTPD = unit('httpd.service')
GITLAB = Service('GitLab 内置 Nginx', '/opt/gitlab/bin/gitlab-ctl status nginx',
                 '/opt/gitlab/bin/gitlab-ctl start nginx', 'gitlab')


def resolve(site, containers):
    kind = site.get('server')
    path = site.get('path') or ''
    if kind == 'GitLab · Nginx' and path.startswith('/var/opt/gitlab/nginx/conf/'):
        return GITLAB
    if kind in ('Nginx', '宝塔 · Nginx') and path.startswith(('/etc/nginx/', '/www/server/', '/usr/local/nginx/')):
        return NGINX
    if kind in ('Apache', '宝塔 · Apache'):
        if path.startswith('/etc/apache2/'):
            return APACHE
        if path.startswith(('/etc/httpd/', '/www/server/', '/usr/local/apache2/')):
            return HTTPD
    if kind not in ('Docker · Nginx', 'Docker · Apache'):
        return None
    ids = set()
    for c in containers:
        m = re.fullmatch(r'/var/lib/docker/containers/([0-9a-f]{64})/config\.v2\.json', c.get('path', ''))
        if not m or not re.fullmatch(r'(?:docker\.io/)?(?:library/)?(?:nginx|httpd)(?::[\w.-]+)?', c.get('image', '')):
            continue
        mounts = [v.split(' → ', 1)[0] for v in c.get('mounts', [])]
        if path in (c.get('path'), c.get('hostPath')) or any(
                p.startswith('/') and p != '/' and (p == path or path.startswith(p.rstrip('/') + '/'))
                for p in mounts):
            ids.add(m[1])
    if len(ids) != 1:
        return None
    cid = ids.pop()
    docker = '/usr/bin/docker --host=unix:///var/run/docker.sock container '
    return Service('Docker · ' + cid[:12], docker + "inspect --format '{{.State.Status}}' " + cid,
                   docker + 'start ' + cid, 'docker')


def bind(report):
    result = {}
    for i, site in enumerate(report.get('sites', [])):
        service = resolve(site, report.get('containers', []))
        if service:
            result[i] = service
            site['service'] = dict(name=service.name, check=service.check, start=service.start)
    return result


def _run(client, cmd):
    # Do not display remote diagnostic output or accept interactive prompts.
    with client.get_transport().open_session(timeout=6) as channel:
        timer = threading.Timer(22, channel.close)
        timer.daemon = True
        timer.start()
        try:
            channel.settimeout(18)
            channel.set_combine_stderr(True)
            channel.exec_command(cmd)
            channel.shutdown_write()
            data = bytearray()
            while len(data) < 4096:
                part = channel.recv(1024)
                if not part:
                    return channel.recv_exit_status(), bytes(data).strip()
                data.extend(part)
            return -1, b''
        finally:
            timer.cancel()


def status(client, service):
    code, value = _run(client, service.check)
    if service.engine == 'docker':
        if code == 0 and value == b'running':
            return 'running'
        if code == 0 and value in (b'exited', b'created'):
            return 'stopped'
    elif service.engine == 'gitlab':
        if code == 0 and value.startswith(b'run: nginx:'):
            return 'running'
        if code in (0, 3) and value.startswith(b'down: nginx:'):
            return 'stopped'
    else:
        if code == 0 and value == b'active':
            return 'running'
        if code == 3 and value in (b'inactive', b'failed'):
            return 'stopped'
    return 'unknown'


def perform(client, service, start=False):
    current = status(client, service)
    if current == 'running':
        return current, '服务正在运行。请打开原站核对页面和后端响应。'
    if current != 'stopped':
        return 'unknown', '无法确认服务状态。请检查服务安装、SSH 权限和管理命令。'
    if not start:
        return 'stopped', '服务已停止。只可在允许修改的隔离副本上启动。'
    if _run(client, service.start)[0] != 0:
        return 'unknown', '启动未成功或超时。请检查本机权限、配置与依赖，再核对状态。'
    if status(client, service) != 'running':
        return 'unknown', '已请求启动，尚未确认服务运行。请稍后刷新状态。'
    return 'running', '服务已启动。请打开原站核对页面和后端响应。'
