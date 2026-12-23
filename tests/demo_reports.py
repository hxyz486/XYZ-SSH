"""Synthetic UI fixtures. A clean checkout never needs a case file or saved session."""


def demo_report(secondary=False):
    kernel = '/proc/version'
    def fact(group, title, value, path, status='配置'):
        return dict(group=group, title=title, value=value, path=path, status=status, basis='本地生成的示例')

    port = '8081' if secondary else '13000'
    stages = [dict(name=name, readBytes=1024, folders=3, requests=6, elapsed=0.1, errors=0, warnings=0)
              for name in ('系统与连接', '应用栈')]
    info = [fact('系统与连接', '主机名', 'worker' if secondary else 'shop', '/etc/hostname'),
            fact('系统与连接', '内核版本', '3.10.0-1127.19.1.el7.x86_64', kernel),
            fact('系统与连接', '内核编译时间', '2020-08-25', kernel),
            fact('服务端口', '应用端口', port, '/etc/nginx/conf.d/shop.conf', '启用链接')]
    sites = [dict(name=name+'.example', server='Nginx', root='/srv/'+name, entry='/srv/'+name+'/index.html',
                  ports=port, path='/etc/nginx/conf.d/'+name+'.conf', status='入口可见', advice='演示站点')
             for name in ('store', 'portal')]
    report = dict(name='演示应用' if not secondary else '演示节点', root='/', mode='quick',
                  timestamp='2026-01-01T02:00:00Z', format='XYZ-SSH/3', items=[], sites=sites,
                  databases=[], basicInfo=info, containers=[], checked=10, folders=6, readBytes=2048,
                  warnings=[], elapsed=0.2, collection=dict(stages=stages, readLimit=65536, folderLimit=64, errors=0))
    if secondary:
        return report
    info.append(fact('网站与应用', '后台 Spring Boot 版本', '1.5.8.RELEASE', '/srv/shop.jar', '待复核'))
    for service in ('shop', 'catalog', 'checkout'):
        report['items'].append(dict(kind='框架', title='Spring Boot', value='1.5.8.RELEASE', level='声明',
                                    path='/srv/'+service+'.jar', basis='演示清单'))
    for i, name in enumerate(('nginx-admin', 'db', 'frontend', 'worker', 'cache')):
        base = f'/var/lib/docker/containers/demo{i}/'
        ports = ['8000 → 80/tcp'] if i == 0 else ['3307 → 3306/tcp'] if i == 1 else []
        container = dict(name=name, image='sample/'+name, path=base+'config.v2.json',
                         hostPath=base+'hostconfig.json', network='bridge', project='demo', purpose='示例服务',
                         state='运行中' if i < 2 else '已停止', ports=ports,
                         mounts=[f'/srv/{name}/{j} → /data/{j}' for j in range(4 if i < 2 else 3)],
                         started='2026-01-01T01:00:00Z',
                         finished='2025-12-31T23:59:00Z' if i < 2 else '2026-01-01T01:30:00Z')
        report['containers'].append(container)
        report['items'].append(dict(kind='容器', title=name, value=container['image'], level='配置',
                                    path=container['path'], basis='演示清单'))
        if ports:
            info.append(fact('服务端口', name, ports[0], container['hostPath']))
    report['databases'].append(dict(name='ry', engine='InnoDB', path='/var/lib/mysql/ry', note='示例库',
                                    tables=[dict(name='inventory', path='/var/lib/mysql/ry/inventory.ibd',
                                                 cols=['id'], preview=[], rows=None, note='')]))
    return report
