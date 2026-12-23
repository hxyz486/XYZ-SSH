"""Desktop interaction regression with synthetic profiles and reports."""
from pathlib import Path
from playwright.sync_api import sync_playwright
from ui import build,profiles
import json,sqlite3
root=build.parent
from demo_reports import demo_report
def run(page):
    errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.on("console",lambda e:errors.append(e.text) if e.type=="error" else None)
    page.set_default_timeout(2400)
    page.set_viewport_size({"width":1360,"height":820})
    page.add_init_script("window.sent=[];window.ipc={postMessage:v=>sent.push(JSON.parse(v))}")
    page.goto((build/"index.html").as_uri())
    def emit(typ,id=1,**kw):
        page.evaluate("m=>window.receive(m)",dict(type=typ,id=id,**kw))
    def click(sel):page.locator(sel).first.click()
    def tab(name):page.locator(".audit-tabs button",has_text=name).click()
    def shot(name):
        page.mouse.move(1,1)
        page.wait_for_timeout(180);page.screenshot(path=build/(name+".png"))
    def start(i):
        page.locator('.entry .connect').nth(i-1).click()
        assert page.locator('#autoAnalyze').is_checked()
        click('#go')
        emit("ready",id=i)
        emit("analysisStart",id=i,deep=False,root="/")
        emit("analysisProgress",id=i,message="读取站点配置")
        assert page.locator("#audit").is_visible()
        assert page.locator("#auditStep").inner_text()=="读取站点配置",errors
        report=demo_report(secondary=i==2)
        emit("analysisResult",id=i,report=report)
        return report
    emit("config",original=True,config=dict(profiles=profiles,snippets=[],font=15,theme="light"))
    r=start(1)
    assert "Spring Boot" in page.locator("#audit").inner_text(),errors
    assert "基础信息" in page.locator(".audit-tabs .chosen").inner_text()
    assert page.inner_text("#sidebar h3")=="分析项目"
    assert page.evaluate("document.querySelector('.audit-tabs').getBoundingClientRect().top<document.querySelector('.session-tools').getBoundingClientRect().top")
    assert "考点" not in page.locator("#audit").inner_text()
    assert "3.10.0-1127.19.1.el7.x86_64" in page.locator("#audit").inner_text()
    assert "192.0.2.10:22" in page.locator("#audit").inner_text()
    assert "13000" in page.locator("#audit").inner_text()
    shot("analysis")
    click(".collection-log summary")
    assert page.locator(".stage-line").count()==len(r["collection"]["stages"])
    shot("coverage")
    click(".collection-log summary")
    click(".fact-row summary")
    assert page.locator(".fact-basis .sourceLine").first.is_visible()
    click(".show-sources")
    assert page.locator(".fact-row details[open]").count()==page.locator(".fact-row").count()
    click(".show-sources")
    page.fill(".overview-filter input","后台 Spring Boot 版本")
    assert page.locator(".fact-row").count()==1
    click(".copy-fact")
    assert page.evaluate("sent.at(-1).op==='copy' && sent.at(-1).data==='1.5.8.RELEASE'")
    page.fill(".overview-filter input","3307")
    assert "3307 → 3306/tcp" in page.locator(".fact-row").first.inner_text()
    click(".fact-row summary")
    click(".fact-basis .sourceLine button[title='在 SFTP 中定位']")
    assert page.evaluate("sent.some(m=>m.op==='files' && m.path.includes('/var/lib/docker/containers/'))"),page.evaluate("sent.slice(-5).map(m=>[m.op,m.path])")
    assert page.is_visible("#pane") and not page.is_visible("#terms")
    click("#hidefiles")
    page.fill(".overview-filter input","")
    tab("网站");shot("sites")
    assert page.locator(".site-card").count()==2
    tab("应用栈");page.locator(".audit-search input").fill("spring")
    assert page.locator(".finding").count()>=3
    tab("容器")
    assert page.locator(".container-card").count()==5
    assert page.locator(".container-card .tag",has_text="运行中").count()==2
    assert "8000 → 80/tcp" in page.locator(".container-list").inner_text()
    page.evaluate("document.getElementById('toast').hidden=true")
    shot("containers")
    page.locator(".snapshot-tabs button",has_text="数据挂载").click()
    assert page.locator(".mount-value").count()==17
    page.locator(".snapshot-tabs button",has_text="网络与编排").click()
    assert "3307" in page.locator(".container-list").inner_text()
    page.locator(".snapshot-tabs button",has_text="时间线").click()
    assert page.locator(".timeline details").count()==10
    page.fill(".snapshot-bar input","nginx-admin")
    assert page.locator(".timeline details").count()==2
    page.fill(".snapshot-bar input","")
    page.locator(".snapshot-tabs button",has_text="服务总览").click()
    click(".export");click("#saveReport")
    document=page.evaluate("sent.at(-1)")
    assert "questions" not in document["report"] and "考点" not in str(document)
    assert len(document["report"]["containers"])==5 and document["report"]["basicInfo"]==r["basicInfo"]
    assert all(v in document["markdown"] for v in ["## 基础信息","### 系统与连接","### 服务端口","## 容器服务","3307 → 3306/tcp"])
    tab("数据库")
    click(".db-top .primary")
    assert page.locator("#dbName").input_value()=="ry"
    page.fill("#dbUser","readonly")
    page.fill("#dbPassword","fixture")
    click("#dbForm .primary")
    assert page.evaluate("sent.at(-1).op")=="dbConnect"
    assert page.locator("#dbPassword").count()==0
    tables=[dict(name="outbound_order",cols=["id","order_no","warehouse_code","qty","shipped_at","password"],hiddenCols=["password"],note="按可见主键排序。",preview=[],rows=None)]
    tables.extend(dict(name=n,cols=["id","qty"],note="",rows=None,preview=[]) for n in ["inbound_order","inventory","product","product_sku","stock_move","warehouse"])
    emit("dbCatalog",database=dict(name="wms",engine="MySQL",note="只读连接，每页 50 行。业务字段最多显示 16,384 个字符。",tables=tables))
    assert "读取中" in page.inner_text(".page-controls")
    assert page.evaluate("sent.at(-1).op")=="dbPage"
    rows=[dict(id=i,order_no="OB20261031-"+str(i).zfill(4),warehouse_code=["SELF","3PL-SF","3PL-HX"][i%3],qty=i%9+10,shipped_at=f"2026-10-31 09:{i:02d}:00") for i in range(1,51)]
    emit("dbRows",data=dict(cols=tables[0]["cols"][:-1],preview=rows,page=0,more=True,index=0))
    assert page.locator("tbody tr").count()==50
    shot("database")
    page.locator(".page-controls button",has_text="下一页").click()
    assert page.evaluate("sent.at(-1).page") == 1
    emit("dbRows",data=dict(cols=tables[0]["cols"][:-1],preview=rows[:6],page=1,more=False,index=0))
    assert '第 2 页' in page.locator("#audit").inner_text()
    click(".export")
    assert not page.locator("#withRecords").is_checked()
    click("#saveReport")
    assert page.evaluate("sent.at(-1).op==='export' && !JSON.stringify(sent.at(-1)).includes('OB20261031')")
    click(".table-scroll tbody td:nth-child(2)")
    assert "OB20261031-0001" in page.locator("#recordView").inner_text()
    click("#cancel")
    click(".table-scroll tbody input")
    click(".add-rows");click(".export")
    assert page.locator("#withRecords").is_checked()
    page.fill("#reference","XYZ 2026-01");page.fill("#reportRemark","出库单核查")
    click("#saveReport")
    data=page.evaluate("sent.at(-1)")
    assert data["report"]["reference"]=="XYZ 2026-01"
    group=data["report"]["excerpts"][0]
    assert group["records"]==[dict(position=51,values=rows[0])] and group["page"]==2
    assert "OB20261031-0001" in data["markdown"] and "OB20261031-0002" not in str(data)
    assert '"preview"' not in json.dumps(data) and "fixture" not in str(data)
    click(".export");page.uncheck("#withRecords");click("#saveReport")
    assert page.evaluate("!JSON.stringify(sent.at(-1)).includes('OB20261031')")
    click(".export");click(".excerpt-entry button");click("#cancel")
    for w,h in [(1180,660),(930,590),(800,550),(740,510)]:
        page.set_viewport_size({"width":w,"height":h})
        for section in ["数据库","基础信息","网站","容器","应用栈"]:
            tab(section)
            for parent in ["body","main","#work","#bar","#audit",".audit-content"]:
                assert page.eval_on_selector(parent,"e=>e.scrollWidth<=e.clientWidth+2"),(section,w,parent)
        if w==930:shot("analysis-compact")
    page.set_viewport_size({"width":1280,"height":780})
    tab("数据库")
    click(".db-top button")
    emit("dbClosed")
    record=dict(id="12",username="demo-12",real_name="林示例",phone="202-555-0134",email="demo@example.invalid",ip="192.0.2.3",address="示例市测试路 8 号",note="<b>样本</b>\n核对 | 时间",code=None)
    meta=dict(name="accounts",cols=[*record,"password_hash"],hiddenCols=["password_hash"],preview=[dict(id="DO-NOT-EXPORT")],note="",rows=64)
    db=dict(name="people.db",path="/data/people.db",engine="SQLite",tables=[meta],sourceSha256="c"*64)
    r2=dict(r,databases=[db,*r["databases"]],resultId="demo",root="/data/people.db",mode="deep",
            items=r["items"]+[dict(title="other.sql.gz",kind="数据文件",path="/data/other.sql.gz",value="SQL 备份")])
    emit("analysisResult",report=r2)
    assert "other.sql.gz" in page.locator(".db-top select").inner_text()
    assert "DO-NOT-EXPORT" in page.inner_text(".table-scroll")
    request=page.evaluate("sent.at(-1)")
    assert request["op"]=="dbFilePage" and request["source"]==0 and request["resultId"]=="demo"
    assert "path" not in request and "db" not in request
    results=dict(index=0,cols=list(record),page=0,hiddenCols=["password_hash"],preview=[record,dict(record,username="demo-13",real_name="明示例")],
                 more=True,maxPages=2,note="SQLite 主文件快照，未合并 WAL。",sourceSha256="c"*64,readAt=r2["timestamp"])
    emit("dbFileRows",requestId=request["requestId"],data=results)
    assert page.locator(".table-scroll tbody tr").count()==2 and not page.locator(".table-scroll b").count()
    page.fill(".row-tools input","林示例")
    assert page.locator(".table-scroll tbody tr").count()==1
    click(".add-rows")
    page.evaluate("document.getElementById('toast').hidden=true")
    shot("records")
    click(".export")
    page.fill("#reportRemark","核对账号资料与来源文件")
    shot("report")
    click("#saveReport")
    result=page.evaluate("sent.at(-1)")
    assert result["report"]["excerpts"][0]["records"]==[dict(position=1,values=record)]
    assert "DO-NOT-EXPORT" not in str(result) and "demo-13" not in str(result)
    assert "202-555-0134" in result["markdown"] and "c"*64 in result["markdown"] and "*NULL*" in result["markdown"]
    assert "<b>样本" not in result["markdown"] and "password" in result["markdown"]
    page.fill(".jump-page","2");page.press(".jump-page","Enter")
    request=page.evaluate("sent.at(-1)")
    assert request["page"]==1 and not request["refresh"]
    emit("dbFileRows",requestId=request["requestId"],data=dict(results,page=1,more=False))
    page.locator(".page-controls button",has_text="刷新").click()
    assert page.evaluate("sent.at(-1).refresh")
    page.locator(".db-top button",has_text="取消读取").click()
    assert page.evaluate("sent.at(-1).op==='dbFileCancel'")
    emit("dbFileError",requestId=request["requestId"]+1,message="过期响应")
    assert "过期响应" not in page.locator("#audit").inner_text()
    click("#rootTab")
    r3=start(2)
    assert "8081" in page.locator("#audit").inner_text()
    assert "启用链接" in page.locator("#audit").inner_text()
    page.set_viewport_size({"width":1440,"height":940})
    assert page.locator(".fact-title",has_text="内核编译时间").evaluate("el=>el.clientHeight<25")
    shot("basic-info")
    page.set_viewport_size({"width":1280,"height":780})
    tab("多机对照");shot("multi")
    assert page.locator(".compare-grid th[scope=col]").count()==2
    assert 'Spring Boot' in page.inner_text('.compare-grid') and '8081' in page.inner_text('.compare-grid')
    click(".compare-export")
    comparison=page.evaluate("sent.at(-1)")
    assert comparison['op']=='export' and len(comparison['report']['servers'])==2
    assert 'Spring Boot' in comparison['markdown'] and '8081' in comparison['markdown']
    assert 'OB20261031' not in str(comparison) and 'XY_PRIVATE_MARKER' not in str(comparison)
    def pack(name,engine,keys):
        return dict(name=name,engine=engine,path="/fixture/"+name,note="fixture",tables=[
            dict(name=k,cols=["id"],rows=7,path="/fixture/"+k,note="",preview=[]) for k in keys])
    emit("analysisResult",id=1,report=dict(r2,databases=[pack("test.sql","SQL 备份",["a","b","c","d"])]))
    emit("analysisResult",id=2,report=dict(r3,databases=[pack("forms","MyISAM",["a","b"]),pack("forms","InnoDB",["c","e","f"])]))
    tab("多机对照")
    expected="3 张同名 · 仅备份 1 张 · 仅目录 2 张"
    assert expected in page.inner_text(".compare-grid")
    click(".compare-export")
    assert expected in page.evaluate("sent.at(-1).markdown")
    tab("数据库")
    assert "MyISAM" in page.inner_text(".db-top")
    assert "分析数据目录" in page.inner_text(".table-detail")
    click(".db-top .primary")
    assert page.locator("#dbName").input_value()=="forms"
    click("#cancel")
    tab("多机对照")
    click(".export")
    assert not page.locator("#withRecords").is_checked()
    click("#cancel")
    click("#terminalTab");click("#files")
    emit("listing",id=2,path="/data",items=[dict(name="test.db",size=40,dir=False,mode="644")])
    click(".inspect-item")
    assert page.evaluate("sent.at(-1).op==='analyze' && sent.at(-1).root==='/data/test.db'")
    emit("analysisStart",id=2,deep=True,root="/data/test.db")
    page.locator(".audit-head button",has_text="停止").click()
    assert page.evaluate("sent.at(-1).op")=="stopAnalysis"
    emit("analysisStopped",id=2)
    sample=dict(group="网站与应用",title="业务账号",value="check@example.invalid",status="待复核",sensitive=True,basis="测试",path="/data/test.db")
    emit("analysisResult",id=2,report=dict(r,basicInfo=[*r["basicInfo"],sample]))
    tab("基础信息")
    page.fill(".overview-filter input","待复核")
    assert page.locator(".fact-row").count()==2 and "check@example.invalid" in page.locator(".fact-grid").last.inner_text()
    page.fill(".overview-filter input","check@example.invalid")
    assert page.locator(".fact-row").count()==1
    click(".export")
    assert page.locator("#withBusiness").is_checked()
    click("#saveReport")
    assert "check@example.invalid" in page.evaluate("sent.at(-1).markdown")
    click(".export");page.uncheck("#withBusiness");click("#saveReport")
    assert "check@example.invalid" not in page.evaluate("JSON.stringify(sent.at(-1))")
    dangerous='<img src=x onerror=alert(1)>'
    r["items"].append(dict(kind="组件",title=dangerous,value=dangerous,basis=dangerous,path=dangerous,level="声明"))
    emit("analysisResult",id=2,report=r)
    tab("应用栈")
    assert dangerous in page.locator("#audit").inner_text() and page.locator("#audit img").count()==0
    emit("exit",id=2,message="会话已结束")
    assert not errors,errors
    # Exercise the production PVE reader via the synthetic SFTP fixture.
    import sys, threading
    sys.path.insert(0,str(root/'analysis/tests'))
    from test_pve_info import Sftp, RemoteReader, SftpTree, progress_sink
    token=progress_sink.set(lambda _: None)
    try:
        report=RemoteReader(SftpTree(Sftp(),threading.Event(),False,'/'),'PVE 演示服务器',False).run()
    finally:
        progress_sink.reset(token)
    report.update(elapsed=0.5,resultId="b"*32)
    report['sites']=[dict(name='门户',entry='/var/www/html/index.html',root='/var/www/html',
        status='入口可见',server="Nginx",ports="8081",path='/etc/nginx/conf.d/portal.conf',
        advice='请核对资源。',staticPreview=True,webUrls=['http://192.0.2.10:8081/'],
        service=dict(name='nginx.service',check='查询服务状态',start='仅限隔离副本'))]
    def last(op):return page.evaluate("op=>sent.findLast(m=>m.op===op)",op)
    click("#rootTab")
    click(".entry.ssh .connect")
    click("#go")
    emit("ready",id=3)
    emit("analysisResult",id=3,report=report)
    archive=last("archive")
    assert 'PVE 虚拟化' in archive['markdown'] and 'resultId' not in archive['report']
    assert 'key' not in archive['report']['server']
    emit('archiveError',id=3,requestId=archive['requestId'],message='演示写入错误')
    assert "重试归档" in page.inner_text('#saveState')
    assert page.locator('#toast').is_visible() and '演示写入错误' in page.inner_text('#toast')
    click('.storage-button')
    archive=last('archive')
    emit('archived',id=3,requestId=archive['requestId'],key='server/1',path='fixture')
    assert "打开本次归档" in page.inner_text('#saveState')
    assert page.locator('#toast').is_hidden()
    click('.pve-link')
    assert '8.2-4' in page.inner_text('.facts[data-group="PVE 虚拟化"]')
    shot('pve')
    assert last('sitePreview')['index']==0 and not last('openUrl') and not last('siteService')
    click('[data-view=sites]')
    url='http://127.0.0.1:22002/'+'1'*32+'/'
    emit('siteReady',id=3,index=0,resultId=report['resultId'],assets=2,skipped=0,url=url)
    assert not last('openUrl')
    click('.preview-actions .primary')
    assert last('openUrl')['url']==url
    page.get_by_text("副本服务",exact=True).click()
    assert last("siteService")["action"]=="status"
    assert page.locator("#serviceStart").is_disabled()
    emit("siteServiceResult",id=3,index=0,resultId=report["resultId"],state="stopped",message="服务已停止。")
    assert page.locator("#serviceStart").is_disabled()
    click("#confirmCopy")
    click("#serviceStart")
    assert last("siteService")["confirmedCopy"] and last("siteService")["action"]=="start"
    emit("siteServiceResult",id=3,index=0,resultId=report["resultId"],state="running",message="服务已启动。")
    click("#cancel")
    assert '页面待核对' in page.inner_text('#audit')
    shot("site-preview")
    click("#archives")
    emit('archiveList',items=[dict(name='PVE 演示服务器',host='192.0.2.10',port=22,root='/',mode='quick',
         timestamp=report['timestamp'],key="server/1")],requestId=last("archiveList")['requestId'],path='test')
    page.fill("#archiveSearch","不存在的目录")
    assert page.locator('.history-item').count()==0
    page.fill("#archiveSearch","pve")
    click(".history-item")
    emit("archiveRead",requestId=last("archiveRead")['requestId'],key='server/1',path='fixture',report=archive['report'])
    assert page.locator('.offline-tab.chosen').is_visible()
    assert not page.locator('#terminalTab').is_visible()
    click("[data-view=sites]")
    assert not page.locator('.preview-actions button').count()
    click(".offline-tab button")
    assert not errors,errors
if __name__=="__main__":
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True)
        try:
            run(b.new_page(offline=True))
            print("Analysis UI checks passed")
        finally:b.close()
