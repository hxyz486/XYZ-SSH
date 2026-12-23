"""Database interaction with local, synthetic IPC and no remote connections."""
from playwright.sync_api import sync_playwright
from ui import profiles, build


def run(page):
    errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.set_default_timeout(3100)
    page.add_init_script("window.sent=[]; window.ipc={postMessage:v=>sent.push(JSON.parse(v))}")
    page.goto((build/'index.html').as_uri())
    def emit(event,id=1,**fields):
        page.evaluate("m=>window.receive(m)",dict(type=event,id=id,**fields))
        assert not errors,errors
    def last(op):
        return page.evaluate("op=>sent.findLast(m=>m.op===op)",op)
    def tab(target):
        page.click("[data-view="+target+"]")
    def finish(result,req=None):
        emit("dbWorkDone",requestId=req or last("dbWork")["requestId"],result=result)
    def receive_rows(i,p,digest,n,more=False):
        req=last("dbFilePage")
        assert (req["index"],req["page"])==(i,p)
        emit("dbFileRows",requestId=req["requestId"],data=dict(index=i,page=p,cols=["id","name"],
             preview=[dict(id=50*p+j+1,name="订单 · 样本 "+str(50*p+j+1)) for j in range(n)],
             more=more,pageSize=50,sourceSha256=digest))
    def table(name,n,**kw):
        return dict(name=name,cols=["id","name"],rows=n,path="",note="",preview=[],**kw)
    emit("config",original=True,config=dict(profiles=profiles,snippets=[],font=15,theme="light"))
    page.click(".entry .connect");page.click("#go");emit("ready")
    tables=[table("orders",120,physicalPreview=True),table("empty",0),table("unknown",0,countUnknown=True),
            table("shipments",254,physicalPreview=True)]
    source=dict(name="shop",engine="InnoDB",path="/var/lib/mysql/shop",tables=tables)
    site=dict(name="shop.test",server="Nginx",entry="/var/www/shop/index.php",root="/var/www/shop",
              ports="8080",path="/etc/nginx/shop.conf",webUrls=["http://192.0.2.1:8080/"],status="入口可见")
    info=dict(title="后台登录地址",group="网站与应用",path="/logs/sample",status="历史日志",
              value="https://shop.test/console",basis="示例记录")
    report=dict(root="/",name="example",format="XYZ-SSH/3",timestamp="2026-01-01T00:00:00Z",mode="quick",
        resultId="f"*32,readBytes=123,folders=4,checked=2,items=[],databases=[source],sites=[site],
        containers=[],basicInfo=[info,dict(info,group="PVE 虚拟化",title="管理地址",value="https://pve.test:8006/"),
            dict(info,value="https://shop.test/console?session=omit"),dict(info,path="",value="https://missing.test/")],warnings=[])
    emit("analysisResult",report=report)
    assert info["value"] in page.inner_text(".web-summary")
    assert not any(x in page.inner_text(".web-summary") for x in ("pve.test","?session","missing.test"))
    page.locator(".web-summary summary").click()
    assert "/logs/sample" in page.inner_text(".web-summary")
    tab("db")
    receive_rows(0,0,"a"*64,50,True)
    page.get_by_text("下一页",exact=True).click()
    assert last("dbFilePage")["digest"]=="a"*64
    receive_rows(0,1,"a"*64,50,True)
    page.click(".hide-empty")
    assert "empty" not in page.inner_text(".db-names") and "unknown" in page.inner_text(".db-names")
    page.select_option(".db-search-line select","1")
    page.fill(".db-search-line input","样本 103")
    page.press(".db-search-line input","Enter")
    task=last("dbWork")
    assert task["allTables"] and not task["regex"] and task["query"]=="样本 103"
    assert "localPath" not in task and task["index"]==0 and task["digest"]=="a"*64
    emit("dbWorkProgress",requestId=task["requestId"],scanned=120,count=1)
    assert "120" in page.inner_text("#dbWorkProgress")
    hit=dict(index=3,position=103,column="name",text="订单 · 样本 103",digest="b"*64)
    data=dict(hits=[hit],count=1,tables=2,scanned=374,skipped=2,perTable={"3":1},empty=[1])
    finish(data,task["requestId"]+1)
    assert not page.locator(".db-hit").count()
    finish(data)
    page.screenshot(path=build/"db-search.png")
    page.click(".db-hit")
    assert last("dbFilePage")["digest"]=="b"*64
    receive_rows(3,2,"b"*64,50,True)
    assert "103" in page.inner_text(".table-scroll td.found")
    assert page.inner_text(".table-detail h2")=="shipments"
    tab("overview");tab("db")
    assert page.input_value(".db-search-line input")=="样本 103"
    page.select_option(".db-format","1")
    page.click(".export-matches")
    task=last("dbWork")
    assert task["format"]=="json" and task["filtered"] and task["index"]==3 and task["query"]=="样本 103"
    finish(dict(count=1,columns=2))
    page.click(".db-regex")
    page.fill(".db-search-line input","[")
    page.click(".db-find")
    assert last("dbWork")["regex"]
    emit("dbWorkError",requestId=last("dbWork")["requestId"],message="无效正则")
    assert "无效正则" in page.inner_text(".problem")
    page.fill(".db-search-line input","^订单")
    page.click(".db-find")
    page.get_by_text("取消任务",exact=True).click()
    assert last("dbWorkStop")["requestId"]==last("dbWork")["requestId"]
    emit("dbWorkError",requestId=last("dbWork")["requestId"],message="已取消")
    page.click(".db-top .primary")
    page.fill("#dbName","shop")
    page.fill("#dbUser","reader")
    page.click("#dbForm .primary")
    emit("dbCatalog",database=dict(name="shop",engine="MySQL",connectionId="abc",tables=[
        table("first",None),table("second",None)]))
    emit("dbRows",data=dict(index=0,cols=["id"],page=0,more=False,preview=[]))
    page.click(".hide-empty")
    task=last("dbWork")
    assert task["action"]=="empty" and task["live"] and task["connectionId"]=="abc"
    finish(dict(empty=[0,1]))
    assert "取消隐藏" in page.inner_text(".db-names")
    page.click(".hide-empty")
    assert page.locator(".db-names button").count()==2
    for width in (740,1100,1480):
        page.set_viewport_size(dict(width=width,height=665))
        assert page.eval_on_selector(".db-content","x=>x.scrollWidth<=x.clientWidth+2")
    assert not errors,errors
    print("PASS database scope, text and regex, progress, cancellation, digest, jump to row 103, export and empty filtering")


if __name__=="__main__":
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        try:run(browser.new_page(offline=True,viewport=dict(width=1390,height=860)))
        finally:browser.close()
