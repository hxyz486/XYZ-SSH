"""Render the article examples offline. No user profile, case or network data."""
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from datetime import datetime, timedelta

from playwright.sync_api import sync_playwright
from ui import build

sys.path.insert(0, str(build.parent/'analysis'/'tests'))
from test_samples import Snapshot, page_file
from samples import stream_table
from table_tasks import card_summary, run

OUT = build / 'article'
WHEN = '2026-12-23T03:06:00Z'
ORDER = 'DD-202612-00103'


def fixture():
    with closing(sqlite3.connect(':memory:')) as conn:
        conn.executescript("""
          CREATE TABLE orders (id INTEGER PRIMARY KEY, order_no TEXT, status TEXT, updated_at TEXT);
          CREATE TABLE shipments (id INTEGER PRIMARY KEY, order_no TEXT, status TEXT, updated_at TEXT);
          CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, role TEXT, status TEXT);
          CREATE TABLE returns (id INTEGER PRIMARY KEY, order_no TEXT);
          INSERT INTO users VALUES (1,'示例甲','仓储','启用'), (2,'示例乙','财务','启用');
        """)
        for i in range(1,121):
            number=f'DD-202612-{i:05d}'
            sent=datetime(2026,12,20,12,22)+timedelta(minutes=i)
            updated=sent+timedelta(minutes=95 if i==103 else 1)
            conn.execute('INSERT INTO orders VALUES(?,?,?,?)',
                         (500+i,number,'已退款' if i==103 else '已发货',str(updated)))
            conn.execute('INSERT INTO shipments VALUES(?,?,?,?)',(800+i,number,'已出库',str(sent)))
        conn.commit()
        tables=[]
        for name in ('orders','shipments','users','returns'):
            cols=[c[1] for c in conn.execute('PRAGMA table_info('+name+')')]
            count=conn.execute('SELECT count(*) FROM '+name).fetchone()[0]
            tables.append(dict(name=name,cols=cols,rows=count,path='',preview=[],note=''))
        snap=Snapshot(conn.serialize())
    snap.path='/var/www/shop/data/shop.db'
    db=dict(name='shop.db',engine='SQLite',path=snap.path,sourceSha256=snap.sourceSha256,tables=tables)
    return snap,db


def render(page):
    snap,db=fixture()
    errors=[]
    page.on('pageerror',lambda error:errors.append(str(error)))
    page.set_default_timeout(6200)
    page.add_init_script('window.sent=[];window.ipc={postMessage:v=>sent.push(JSON.parse(v))}')
    page.goto((build/'index.html').as_uri())
    def emit(kind,**values):
        page.evaluate('m=>window.receive(JSON.parse(m))',json.dumps(dict(type=kind,id=1,**values)))
        assert not errors,errors
    def last(op):
        return page.evaluate('op=>sent.findLast(m=>m.op===op)',op)
    def shot(name,selector=None):
        page.mouse.move(1,1)
        page.wait_for_timeout(170)
        dest=OUT / (name+'.png')
        if selector:
            page.locator(selector).screenshot(path=dest)
        else:
            page.screenshot(path=dest)
    def read(index,number=0):
        part=page_file(snap,snap.path,db,index,number)
        return dict(part,index=index,page=number,pageSize=50,readAt=WHEN,sourceSha256=snap.sourceSha256)
    def fulfill():
        req=last('dbFilePage')
        data=read(req['index'],req['page'])
        emit('dbFileRows',requestId=req['requestId'],data=data)
        return data
    p=dict(name='商城演示站',group='练习',user='reader',host='192.0.2.10',port=22,rdp=False,key='',deepAnalyze=True)
    emit('config',original=True,config=dict(profiles=[p],theme='light',snippets=[],font=15))
    page.click('.entry .connect')
    page.click('#go')
    emit('ready')
    emit('analysisStart',root='/',deep=True)
    site=dict(name='shop.example',server='Nginx',entry='/var/www/shop/index.php',root='/var/www/shop',
              ports='8080',webUrls=['http://192.0.2.10:8080/'],path='/etc/nginx/conf.d/shop.conf',status='入口可见')
    facts=[dict(title=title,group='系统与连接',value=value,status='配置',path=path,basis='演示环境')
           for title,value,path in [('主机名','shop-demo','/etc/hostname'),('操作系统','Debian GNU/Linux 12','/etc/os-release'),
                                    ('系统时区','Asia/Shanghai','/etc/timezone')]]
    items=[dict(kind='框架',title='Vue',value='3.5.0',level='依赖',path='/var/www/shop/package.json',basis='依赖声明')]
    report=dict(mode='deep',resultId='d'*32,name=p['name'],format='XYZ-SSH/3',root='/',timestamp=WHEN,
                sites=[site],sshPeer=dict(host=p['host'],port=22),databases=[db],containers=[],warnings=[],
                basicInfo=facts,items=items,elapsed=0.4,readBytes=len(snap.data)+1024,folders=7,checked=9)
    emit('analysisResult',report=report)
    emit('archived',key='sample/1',requestId=last('archive')['requestId'],path='分析数据')
    task=last('dbWork')
    assert task['action']=='cards' and task['indices']==[2]
    emit('dbWorkDone',requestId=task['requestId'],result=dict(cards=[card_summary(2,read(2))]))
    assert '示例甲' in page.inner_text('.web-summary')
    shot('overview')
    page.click('[data-view=db]')
    fulfill()
    page.click('.hide-empty')
    page.select_option('.db-search-line select','1')
    page.fill('.db-search-line input',ORDER)
    page.press('.db-search-line input','Enter')
    task=last('dbWork')
    found=run(task,db['tables'],lambda i:stream_table(snap,db,i,snap.check),snap.check,lambda *args:None)
    assert [(x['index'],x['position']) for x in found['hits']]==[(0,103),(1,103)]
    emit('dbWorkDone',requestId=task['requestId'],result=found)
    shot('search')
    for index in (0,1):
        if index:
            page.click('.db-results summary')
        page.locator('.db-hit').nth(index).click()
        data=fulfill()
        assert data['page']==2 and data['index']==index
        row=page.locator('.table-scroll tr',has_text=ORDER)
        assert row.locator('td.found').count()==1
        assert ('15:40:00','14:05:00')[index] in row.inner_text()
        row.locator('input').check()
        page.wait_for_selector('#toast',state='hidden')
        if index:
            shot('row')
        page.click('.add-rows')
    page.click('.export')
    page.fill('#reference','DEMO-103')
    page.fill('#reportRemark','两张表均使用北京时间。出库状态与退款状态的更新时间相差 95 分钟。实际揽收情况待核对。')
    assert '2 组' in page.inner_text('#excerptTotal') and '2 条' in page.inner_text('#excerptTotal')
    shot('report','#modal')
    page.click('#saveReport')
    result=last('export')
    assert len(result['report']['excerpts'])==2
    assert all(x in result['markdown'] for x in ('15:40:00','14:05:00',snap.sourceSha256))
    assert not errors,errors
    print('PASS offline SQLite example: two row-103 matches, both extracts and SHA-256 in Markdown')


if __name__=='__main__':
    OUT.mkdir(exist_ok=True)
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        try:
            render(browser.new_page(offline=True,viewport=dict(width=1260,height=812),
                                    device_scale_factor=1.5,timezone_id='Asia/Shanghai'))
        finally:
            browser.close()
