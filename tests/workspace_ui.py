"""Independent file views, search, databases, editor and draft isolation. Mocked IPC only."""
from demo_reports import demo_report
from playwright.sync_api import sync_playwright
from ui import profiles, build

def run(page):
    errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.on('console',lambda m:errors.append(m.text) if m.type=='error' else None)
    page.set_default_timeout(3000)
    page.set_viewport_size(dict(width=1330,height=806))
    page.add_init_script("window.sent=[];window.ipc={postMessage:t=>sent.push(JSON.parse(t))}")
    page.goto((build/'index.html').as_uri())
    def emit(event,id=1,**values):
        page.evaluate("m=>window.receive(m)",dict(type=event,id=id,**values))
        assert not errors,errors
    def last(op):
        return page.evaluate("op=>sent.findLast(m=>m.op===op)",op)
    def click(sel):page.locator(sel).first.click()
    def show(sel):return page.locator(sel).first.is_visible()
    def shot(name):
        page.mouse.move(1,1)
        page.wait_for_timeout(160)
        page.screenshot(path=build/(name+".png"))
    def tab(view):click("[data-view="+view+"]")
    emit("config",original=True,config=dict(profiles=profiles,theme="ocean",snippets=[],font=15))
    click(".entry .connect");click("#go");emit("ready")
    table=lambda n,*c:dict(name=n,cols=list(c),rows=124,preview=[],path="",note="")
    source=dict(engine="PostgreSQL 14",name="OID 16390",path="/var/opt/gitlab/postgresql/data/base/16390",tables=[
        table("projects","id","name"),table("users","id","username","email","admin","role"),table("user_sessions","id","user_id")])
    source['tables'].extend(table("catalog_"+str(i),"id") for i in range(1096))
    source['tables'][1].update(physicalPreview=True,path=source['path']+'/17154')
    sql=dict(engine="SQLite",name="shop.db",path="/var/www/shop/shop.db",sourceSha256="3"*64,
        tables=[table("store_member","id","username"),table("store_admin","id","login_name"),
                table("store_admin_log","id","username"),table("sys_user","id","user_name"),table("sys_user_role","user_id","role_id")])
    sample=demo_report()
    base=dict(sample,root="/",mode="deep",databases=[source,sql],resultId="a"*32,
         sites=[dict(name="shop",entry="/var/www/shop/index.php",root="/var/www/shop",server="Nginx",ports="8080",status="入口可见",advice="静态入口",path="/etc/nginx/site.conf")],
         basicInfo=[dict(group="系统与连接",title="内核版本",value="6.3.8-example",path="/proc/version",status="实时",basis="系统报告"),
         dict(group="日志与活动",category="accountAudit",sensitive=True,title="登录失败后成功",value="示例用户甲",status="待复核",path="/logs/demo.log",basis="连续失败三次后成功")])
    emit("analysisResult",report=base)
    assert page.eval_on_selector("#analysisSearch","e=>e.offsetTop < document.querySelector('.audit-tabs').offsetTop")
    assert page.locator("#sidebar .audit-tabs #searchServer").count()==1
    assert page.eval_on_selector("[data-view=accounts]","b=>b.previousElementSibling.dataset.view==='sites'")
    assert len(last("archive")["report"]["accountTables"])==4
    assert "网站账号表匹配" in last("archive")["markdown"]
    tab("sites")
    roles=page.inner_text(".role-panel")
    assert "用户与管理员共用表" in roles and "store_member" in roles and "管理员表" in roles
    assert "store_admin_log" not in roles and "同库角色关系表 sys_user_role" in roles and "登录事件复核" in page.inner_text("#audit")
    shot("account-tables")
    tab("accounts")
    assert page.locator(".role-entry").count()==4
    shot("site-accounts")
    click('[data-key=admin]')
    assert page.locator(".role-entry").count()==2 and "store_member" not in page.inner_text("#audit")
    click('[data-key=role]')
    page.get_by_text("查看关联表 sys_user_role",exact=True).click()
    assert page.inner_text(".table-detail h2")=="sys_user_role"
    old=last("dbFilePage")
    assert old["source"]==1 and old["index"]==4 and old["page"]==0
    tab("sites")
    page.locator(".role-entry",has_text="OID 16390").locator("button").click()
    assert page.inner_text(".table-detail h2")=="users" and "1,099" in page.inner_text(".db-count")
    pending=last("dbFilePage")
    assert pending["source"]==0 and pending["index"]==1 and old["requestId"]!=pending["requestId"]
    emit("dbFileRows",requestId=old["requestId"],data=dict(index=1,cols=["id"],preview=[dict(id="stale")]))
    assert "stale" not in page.inner_text("#audit") and show(".db-top .spinner")
    emit("dbFileError",requestId=pending["requestId"],message="临时读取失败")
    tab("sites");tab("db")
    assert last("dbFilePage")==pending
    page.get_by_text("重试",exact=True).click()
    assert last("dbFilePage")["refresh"]
    page.get_by_text("取消读取",exact=True).click()
    assert "已取消读取" in page.inner_text("#audit")
    page.get_by_text("读取记录",exact=True).click()
    pending=last("dbFilePage")
    emit("dbFileRows",requestId=pending["requestId"],data=dict(index=1,cols=["id","username","email","admin"],
        samplePath=source['tables'][1]['path'],hiddenCols=['encrypted_password'],sourceSha256='4'*64,
        preview=[dict(id=i,username="示例用户"+str(i),email=f"user{i}@example.invalid",admin=i==1) for i in range(1,12)],
        note="PostgreSQL 14 堆页，按元组标志筛选，未验证事务可见性。"))
    assert page.locator(".table-scroll tbody tr").count()==11 and not show(".jump-page")
    shot("physical-preview")
    page.fill(".table-index input","user")
    tab("apps");tab("db")
    assert page.input_value(".table-index input")=="user" and page.inner_text(".table-detail h2")=="users"
    assert last("dbFilePage")==pending and page.locator(".table-scroll tbody tr").count()==11
    page.select_option(".db-top select","1")
    page.fill(".table-index input","admin")
    click(".db-names button")
    m=last("dbFilePage")
    assert m['index']==1 and m['source']==1
    def rows(page,tag):
        m=last("dbFilePage")
        emit("dbFileRows",requestId=m['requestId'],data=dict(index=m['index'],cols=['id','login_name'],page=page,
            more=page==0,maxPages=2,preview=[dict(id=page+1,login_name=tag)],sourceSha256='3'*64))
    rows(0,'第一页');page.get_by_text("下一页",exact=True).click()
    tab("sites");rows(1,'第二页样本');tab("db")
    page.fill(".row-tools input","样本")
    page.check(".table-scroll tbody input")
    page.select_option(".db-top select","0")
    assert page.input_value(".table-index input")=="user" and page.inner_text(".table-detail h2")=="users"
    page.select_option(".db-top select","1")
    assert "第 2 页" in page.inner_text("#audit") and page.input_value(".row-tools input")=="样本"
    assert page.is_checked(".table-scroll tbody input")
    click("#terminalTab");page.fill("#lineInput","echo test")
    click("#files")
    assert show("#pane") and not show("#terms") and not show("#composer") and not show("#bar")
    files=[dict(dir=True,name="public",mode="drwxr-xr-x",mtime=1770467683),dict(dir=False,name="index.html",size=2414,mode="-rw-r--r--",mtime=1770467692),
           dict(dir=False,name="订单说明.txt",size=251,mode="-rw-r--r--",mtime=1770467683)]
    emit("listing",path="/var/www/shop",items=files)
    click("#upload");assert last("files")["action"]=="upload" and last("files")["path"]=="/var/www/shop"
    emit("fileDone",path="/var/www/shop",items=files)
    page.fill("#fileSearch","订单")
    assert page.locator(".file").count()==1
    page.locator(".file").click(button="right")
    page.get_by_text("计算哈希值",exact=True).click()
    req=last("fileInspect")
    assert req["action"]=="hash" and req["path"].endswith("订单说明.txt")
    emit("fileInspectResult",requestId=req["requestId"],result=dict(action="hash",path=req["path"],size=251,hashes={"MD5":"A"*32,"SHA-1":"D"*40,"SHA-256":"F"*64}))
    assert "F"*64 in page.inner_text("#hashResult")
    page.fill("#fileSearch","")
    page.locator(".file",has_text="订单说明.txt").click(button="right")
    shot("file-actions")
    page.get_by_text("导出到本机…",exact=True).click()
    assert last("files")["action"]=="download" and last("files")["path"]==req["path"]
    emit("fileDone",message="已导出")
    page.locator(".file-name",has_text="订单说明").click()
    content="订单核查说明\n\n  第一步  统计支付记录\n  第二步  核对订单状态\n"
    doc=dict(path=req["path"],kind="text",size=251,encoding="UTF-8",newline="LF",editable=True,sha256="b"*64,text=content)
    emit("filePreview",**doc)
    assert page.input_value("#fileText")==content
    page.fill("#fileText",content+"  第三步  保留复核记录\n")
    assert not page.locator("#saveText").is_disabled()
    tab("db")
    assert "第 2 页" in page.inner_text("#audit") and "第二页样本" in page.inner_text("#audit")
    click("#fileNav")
    assert "第三步" in page.input_value("#fileText")
    shot("file-editor")
    page.keyboard.press("Control+s");click("#cancel")
    assert last("files")["action"]=="preview"
    click("#saveText");click("#yes")
    assert last("files")["action"]=="saveText" and last("files")["sha256"]=="b"*64
    emit("fileError",message="远程文件已变更")
    assert "第三步" in page.input_value("#fileText") and "已变更" in page.inner_text("#docNote")
    click("#closeDoc");click("#cancel");assert show("#fileText")
    click("#rootTab");page.locator(".entry .connect").nth(1).click();click("#go");emit("ready",2)
    emit("analysisResult",2,report=dict(base,databases=[],items=[],basicInfo=[]))
    tab("db");assert not show(".table-detail") and "第二页样本" not in page.inner_text("#audit")
    click("#fileNav");emit("listing",2,path="/srv",items=[])
    assert page.input_value("#path")=="/srv" and not show("#fileText")
    page.locator("#tabs .tab").nth(1).click();assert "第三步" in page.input_value("#fileText")
    click("#saveText");click("#yes")
    emit("filePreview",**dict(doc,text=last("files")["text"],sha256="d"*64,saved=True,message="已保存远程文件。"))
    assert page.locator("#saveText").is_disabled()
    click("#closeDoc");click("#searchServer")
    assert not show("#filebar") and not show("#upload")
    page.fill("#searchScope","/var/www/");page.select_option("#searchMode","content")
    page.fill("#remoteQuery","订单");click("#runSearch")
    task=last("fileInspect")
    assert task['path']=="/var/www" and task['action']=="content"
    result=dict(action="content",path="/var/www",query="订单",message="命中 1 项",items=[dict(files[2],path=doc['path'],line=1,snippet="订单核查说明")])
    emit("fileInspectResult",requestId=task["requestId"],result=result)
    assert "第 1 行" in page.inner_text("#fileRows")
    shot("server-search")
    click(".file-name")
    emit("filePreview",**doc)
    assert page.eval_on_selector("#fileText","e=>e.value.slice(e.selectionStart,e.selectionEnd)")=="订单"
    assert page.input_value("#searchInFile")=="订单"
    click("#closeDoc")
    click("#runSearch")
    pending=last("fileInspect")
    click("#closeSearch")
    assert last("fileInspectStop")["requestId"]==pending["requestId"]
    emit("fileInspectResult",requestId=pending["requestId"],result=result)
    assert page.input_value("#remoteQuery")=="" and not page.locator("#fileRows .file").count()
    page.fill("#remoteQuery","说明");page.select_option("#searchMode","name");click("#runSearch")
    assert last("fileInspect")["action"]=="name"
    emit("fileInspectError",requestId=last("fileInspect")["requestId"],message="搜索已停止")
    assert "搜索已停止" in page.inner_text("#fileTask") and not page.is_disabled("#runSearch")
    click("#closeSearch")
    click("#fileNav")
    assert page.input_value("#path")=="/var/www/shop" and page.locator(".file").count()==3
    click("#terminalTab");assert page.input_value("#lineInput")=="echo test"
    page.keyboard.press("Control+Shift+a")
    assert page.evaluate("document.activeElement.id")== "analysisQuery"
    page.eval_on_selector("#analysisQuery","e=>{e.value='基础信息';e.dispatchEvent(new CompositionEvent('compositionend'))}")
    assert "分析目录" in page.inner_text(".analysis-hit:first-child")
    page.fill("#analysisQuery","应用栈 框架 Spring Boot")
    assert "Spring Boot" in page.inner_text(".analysis-hits")
    assert page.locator(".analysis-hit mark").count()
    click(".analysis-hit")
    assert "Spring Boot" in page.inner_text(".audit-list")
    page.fill("#analysisQuery","网站 账号与角色")
    click(".analysis-hit")
    assert page.locator(".role-entry").count()==4
    page.fill("#analysisQuery","数据库 login_name")
    click(".analysis-hit")
    assert page.inner_text(".table-detail h2")=="store_admin" and page.is_visible(".db-columns .found")
    page.fill("#analysisQuery","系统与连接 6.3.8")
    assert "内核版本" in page.inner_text(".analysis-hit")
    click(".analysis-hit");assert page.locator(".fact-row details[open]").count()==1
    page.fill("#analysisQuery","数据库 管理员")
    assert "store_admin" in page.inner_text(".analysis-hits")
    shot("analysis-search")
    page.fill("#analysisQuery","第二页样本")
    assert "store_admin" in page.inner_text(".analysis-hits")
    click(".analysis-hit")
    assert "第 2 页" in page.inner_text("#audit") and page.is_visible(".table-scroll td.found")
    page.select_option(".db-top select","0")
    page.fill("#analysisQuery","第二页样本")
    click(".analysis-hit")
    assert page.is_checked(".table-scroll tbody input")
    assert page.select_option(".db-top select","1")
    for width in [1160,880,740]:
        page.set_viewport_size(dict(width=width,height=540))
        for route in ["#fileNav","#searchServer","[data-view=db]"]:
            click(route)
            for selector in ["body","main","#work","#sidebar","#pane","#filebar","#serverSearch","#table",".file",".file-heading","#audit"]:
                if show(selector):assert page.eval_on_selector(selector,"e=>e.scrollWidth<=e.clientWidth+3"),(width,selector)
    page.select_option(".db-top select","0")
    click(".db-files .secondary")
    assert last("analyze")["root"]=="/var/opt/gitlab/postgresql/data"
    emit("analysisResult",report=dict(base,root=last("analyze")["root"],databases=[source],basicInfo=[],items=[],sites=[]))
    assert page.inner_text(".table-detail h2")=="users"
    tab("overview");assert "6.3.8-example" in page.inner_text("#audit")
    tab("db");assert "1,099" in page.inner_text(".db-count")
    page.select_option(".history","1")
    assert "1,099" in page.inner_text(".db-count")
    page.get_by_text("只读连接并定位此表",exact=True).click()
    assert page.input_value("#dbEngine")=="postgres" and page.input_value("#dbPort")=="5432"
    page.fill("#dbName","synthetic");page.fill("#dbUser","test");click("#dbForm .primary")
    catalog=dict(engine="PostgreSQL",name="synthetic",path="",tables=[
        table("public.orders","id"),table("public.users","id","username"),table("public.empty","id")])
    emit("dbCatalog",database=catalog)
    assert last("dbPage")["index"]==1
    page.locator(".db-names button").nth(0).click()
    page.locator(".db-names button").nth(2).click()
    emit("dbRows",data=dict(index=1,cols=["id"],page=0,preview=[dict(id="stale")]))
    assert last("dbPage")["index"]==2 and "stale" not in page.inner_text("#audit")
    emit("dbRows",data=dict(index=2,cols=["id"],page=0,preview=[]))
    assert "未找到记录" in page.inner_text("#audit")
    requests=page.evaluate("sent.filter(x=>x.op==='dbPage').length")
    tab("accounts");tab("db")
    assert requests==page.evaluate("sent.filter(x=>x.op==='dbPage').length")
    emit("dbClosed")
    emit("analysisResult",report=dict(base,mode="quick",databases=[],resultId="quick-test",
        items=[dict(kind="数据文件",path="/shop.db",title="shop.db",value="SQLite 候选")]))
    assert last("analyze")["root"]=="/shop.db"
    emit("analysisResult",report=dict(base,mode="deep",databases=[dict(sql,path="/shop.db")],
        root="/shop.db",resultId="one-file",items=[]))
    req=last("dbFilePage")
    assert req["resultId"]=="one-file" and req["index"]==0 and req["page"]==0
    emit("dbFileRows",requestId=req["requestId"],data=dict(index=0,cols=["id"],preview=[dict(id=5)],totalRows=1))
    assert "1 条" in page.inner_text(".table-detail .meta")
    assert not errors,errors
    print("PASS isolated editor, search, hashes, export, two SSH tabs, schema links, paginated rows and report selection")

if __name__=='__main__':
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        try:run(browser.new_page(offline=True))
        finally:browser.close()
