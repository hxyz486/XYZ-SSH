"""Offline WebView smoke tests. IPC is an in-memory mock with no backend."""
from pathlib import Path
from playwright.sync_api import sync_playwright

build = Path(__file__).resolve().parents[1] / "build"
profiles = [
    dict(name=name, group=grp, host=host, port=3389 if rdp else 22,
         rdp=rdp, key="", user="" if rdp else "admin")
    for name, grp, host, rdp in [
        ("开发服务器","研发环境","192.0.2.10",False),
        ("测试服务器","研发环境","192.0.2.15",False),
        ("文件存储","研发环境","192.0.2.20",False),
        ("Windows 工作站","研发环境","192.0.2.25",True),
        ("Web 01","云主机","web01.example.com",False),
        ("Web 02","云主机","web02.example.com",False),
        ("数据库","云主机","db.example.com",False),
        ("备份服务器","云主机","198.51.100.8",False)
    ]
]

def run(page):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.set_default_timeout(2500)
    def viewport(w,h):
        page.set_viewport_size(dict(width=w,height=h))
    def shot(name):
        page.mouse.move(1,1)
        page.wait_for_timeout(155)
        page.screenshot(path=build/(name + ".png"))
    def config(data, theme="light"):
        receive(type="config", original=True, config=dict(profiles=data, font=15, snippets=[], theme=theme))
    def receive(**data):
        page.evaluate("m=>window.receive(m)",data)
    def click(sel): page.locator(sel).first.click()
    def visible(sel): return page.locator(sel).first.is_visible()
    viewport(1280,760)
    page.add_init_script("window.sent=[];window.ipc={postMessage:v=>sent.push(JSON.parse(v))}")
    page.goto((build/"index.html").as_uri())
    assert page.title() == "XYZ-SSH" and page.inner_text(".brand b") == "XYZ-SSH"
    assert page.evaluate("typeof window.xyzClose") == "function"
    assert page.evaluate("sent[0]?.op") == "init", errors
    config(profiles)
    shot("home")
    assert page.locator(".entry").count()==len(profiles)
    click("#grid")
    click(".entry.rdp")
    shot("grid")
    click("#list")
    viewport(930,590)
    shot("compact")
    click("#new")
    assert page.is_checked("#autoAnalyze") and page.input_value("#autoDepth")=="deep"
    shot("new")
    page.keyboard.press("Escape")
    viewport(1280,760)
    config([])
    shot("empty")
    config(profiles)
    assert not visible("#sidebar") and visible("header #strip")
    assert not visible("#detail")
    click("#info")
    assert visible("#detail")
    page.select_option("#scope",label="云主机")
    assert page.locator(".entry").count()==4
    click("#all")
    click("#sort")
    assert page.locator("#sort").get_attribute("title")=="按名称降序"
    click("#sort")
    click("#sort")
    page.keyboard.press("Control+k")
    assert page.evaluate("document.activeElement.id")=="filter"
    page.keyboard.insert_text("192.0.2")
    assert page.locator(".entry").count()==4
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    assert page.inner_text("#detail h2")==profiles[1]["name"]
    click("#reset")
    page.fill("#filter","no match")
    assert not visible("#detail") and visible(".empty")
    click("#reset")
    click(".entry .connect")
    assert visible("#profile") and page.locator("#host").input_value()==profiles[0]["host"]
    assert page.input_value("#autoDepth")=="quick"
    page.keyboard.press("Escape")
    click("#desktop")
    assert page.locator("#port").input_value()=="3389"
    page.keyboard.press("Escape")
    click("#snips")
    assert visible("#snippet")
    page.keyboard.press("Escape")
    assert page.locator("#import, #import2").count()==0
    click("#ps")
    assert page.evaluate("sent.filter(s=>s.op==='start').at(-1).shell")=="ps",errors
    receive(id=1, type="ready")
    assert visible(".terminal .xterm") and visible("#work")
    assert visible("header #tabs")
    click("#rootTab")
    assert visible("#home")
    click(".tab:not(#rootTab)")
    assert visible("#work")
    click("#settings")
    for theme in ["black","night","light"]:
        page.select_option("#theme",theme)
        click("#apply")
        bg = page.eval_on_selector("#terms","e=>getComputedStyle(e).backgroundColor")
        assert bg==dict(black="rgb(0, 0, 0)",night="rgb(12, 17, 27)",light="rgb(250, 249, 247)")[theme]
        if theme!="light":
            click("#settings")
    click("#find")
    assert visible("#searchbox")
    page.keyboard.press("Escape")
    assert not visible("#searchbox")
    click("#rootTab")
    page.locator(".entry").first.dblclick()
    assert visible("#profile")
    assert page.is_checked("#rememberPassword")
    page.select_option("#method","key")
    assert not visible("#rememberPassword")
    page.select_option("#method","pass")
    page.uncheck("#rememberPassword")
    page.fill("#pw","disposable-test")
    click("#go")
    assert page.evaluate("sent.filter(s=>s.op==='start').at(-1).shell")=="ssh"
    assert page.evaluate("!sent.findLast(s=>s.op==='start').profile.rememberPassword")
    assert "disposable-test" not in page.evaluate("JSON.stringify(sent.findLast(m=>m.op==='save'))")
    receive(id=2,type="ready")
    assert visible("#audit")
    click("#terminalTab")
    click("#toggle")
    assert page.locator("#sidebar.compact").count()==1
    click("#toggle")
    click("#settings")
    page.select_option("#theme","ocean")
    click("#apply")
    click("#stats")
    receive(type="stats",id=2,data=[100,40,200,120,100,63,0,0,174000])
    receive(type="stats",id=2,data=[200,123,200,120,100,63,0,0,174010])
    click("#files")
    assert page.evaluate("sent.filter(s=>s.op==='files').at(-1).action")=="list"
    receive(type="listing",id=2,items=[
        dict(dir=True,name="Documents",mode="755"),
        dict(dir=True,name="Projects",mode="755"),
        dict(dir=False,name="notes.txt",size=101,mode="644"),
        dict(dir=False,name="README.md",size=2400,mode="644")],path="/home/admin")
    assert page.locator(".metric").count()==3 and page.locator(".file").count()==4
    import base64
    sample = "\x1b[32madmin@dev\x1b[0m:\x1b[34m~\x1b[0m$ \r\n" \
             "  \x1b[36mDocuments/\x1b[0m   \x1b[36mProjects/\x1b[0m   notes.txt   README.md\r\n\r\n" \
             "\x1b[32madmin@dev\x1b[0m:\x1b[34m~\x1b[0m$ "
    receive(type="output",id=2,data=base64.b64encode(sample.encode()).decode())
    assert not visible("#terms") and not visible("#composer") and not visible("#monitor")
    shot("remote-files")
    viewport(880,555)
    shot("small-files")
    click("#hidefiles")
    assert visible("#terms") and visible("#monitor") and not visible("#pane")
    shot("small-terminal")
    viewport(1280,760)
    shot("terminal")
    click("#stats")
    receive(id=2,type="exit",message="会话已结束")
    assert visible("#again")
    click(".tab.chosen button")
    assert not visible("#again")
    receive(id=1,type="exit",message="窗口已关闭")
    click(".tab.chosen button")
    assert visible("#home")
    viewport(1280,760)
    names = [dict(p,name=("名称"*100),group="超长分组"*30,host="2001:db8:1234:4321:1234:1234:1234:1234") for p in profiles * 12]
    config(names)
    click("#grid")
    for w,h in [(1152,678),(1024,730),(800,560),(720,510)]:
        viewport(w,h)
        page.wait_for_timeout(50)
        for sel in ["body","#sidebar","#entries","#tools","#home"]:
            assert page.eval_on_selector(sel,"e=>e.scrollWidth<=e.clientWidth+2"),(sel,w)
    config(profiles)
    assert not errors,errors

    # Exercise bulk selection only in the mock IPC store, including two
    # records on the same endpoint. A narrower search clears hidden marks.
    viewport(1320,800)
    config([profiles[0],dict(profiles[0],name="同址副本"),*profiles[3:]])
    click("#manage")
    click(".entry:first-child .mark")
    click(".entry.rdp")
    click("#list")
    assert page.locator(".mark:checked").count()==2
    click("#deleteChecked")
    assert "同址副本" not in page.inner_text("#question")
    click("#cancel")
    page.fill("#filter","192.0.2.10")
    assert page.locator(".mark:checked").count()==1
    click("#checkAll")
    assert page.locator(".mark:checked").count()==2
    click(".entry:nth-child(2)")
    click("#reset")
    click(".entry.rdp")
    click("#grid")
    shot("bulk")
    click("#deleteChecked")
    click("#yes")
    saved=page.evaluate("sent.findLast(x=>x.op==='save').config")
    assert [x["name"] for x in saved["profiles"]]==["同址副本"]+[x["name"] for x in profiles[4:]]
    assert saved["theme"]=="ocean" and saved["terminalVersion"]==1
    assert len(saved["snippets"])==64
    print(len(saved["snippets"]), "default commands")
    click("#snips")
    page.fill("#snippet","PVE 时间")
    assert "chrony" in page.inner_text("#commands")
    page.fill("#snippet","pve")
    shot("commands")
    click("#saveCmd")
    page.fill("#cmdTitle","测试指令")
    page.fill("#cmdCat","分类甲")
    page.fill("#cmdValue","echo test")
    click("#saveSnippet")
    click("button[title='编辑指令']")
    page.fill("#cmdValue","echo edited")
    click("#saveSnippet")
    assert "echo edited" in page.inner_text("#commands")
    click("button[title='复制命令']")
    assert page.evaluate("sent.at(-1).data")=="echo edited"
    click("button[title='删除指令']")
    click("#yes")
    assert not page.evaluate("sent.findLast(x=>x.op==='save').config.snippets.some(x=>x.command==='echo edited')")
    page.keyboard.press("Escape")
    click(".entry.ssh .connect")
    click("#go")
    receive(id=3,type="ready")
    click("#terminalTab")
    receive(type="output",id=3,data=base64.b64encode(sample.encode()).decode())
    assert not visible("#toast")
    click("#termSnips")
    page.fill("#snippet","PVE 查看虚拟机")
    click(".cmd-insert")
    assert page.input_value("#lineInput")=="qm list"
    page.evaluate("() => new Promise(done=>setTimeout(done,0))")
    assert page.evaluate("document.activeElement.id")=="lineInput"
    click("#local")
    receive(id=4,type="ready")
    assert not page.input_value("#lineInput")
    page.locator(".tab",has_text="同址副本").click()
    assert page.input_value("#lineInput")=="qm list"
    assert page.evaluate("document.activeElement.id")=="lineInput"
    page.keyboard.press("Control+Tab")
    assert not page.input_value("#lineInput")
    page.keyboard.press("Control+Shift+Tab")
    assert page.input_value("#lineInput")=="qm list"
    shot("shell")
    assert not page.evaluate("sent.some(x=>x.op==='input' && x.id===3)")
    click("#sendLine")
    assert page.evaluate("sent.findLast(x=>x.op==='input')")==dict(op="input",id=3,data="qm list\r")
    page.fill("#lineInput","echo one\necho two")
    click("#sendLine")
    assert visible("#question")
    click("#cancel")
    # Reuse an existing server, queue two other SSH profiles and ignore the RDP row.
    click("#rootTab")
    click("#multiConnect")
    assert visible("#bulk")
    for n in (1,2,3):click(f".entry:nth-child({n})")
    shot("batch")
    click("#connectChecked")
    assert "1 / 2" in page.inner_text("#batchStep") and page.input_value("#host")=="web01.example.com"
    page.fill("#pw","fixture-only")
    click("#go")
    assert not visible("#profile")
    receive(type="trust",id=5,address="web01.example.com",alg="test",fp="test 01")
    click("#accept")
    receive(type="ready",id=5)
    assert "2 / 2" in page.inner_text("#batchStep") and page.input_value("#host")=="web02.example.com"
    assert not page.input_value("#pw")
    click("#go")
    receive(type="ready",id=6)
    assert page.locator(".compare-grid th[scope=col]").count()==3
    assert page.input_value(".compare-scope")=="selection"
    assert "fixture-only" not in page.evaluate("JSON.stringify(sent.findLast(m=>m.op==='save'))")
    page.select_option(".compare-scope",label="云主机")
    assert page.locator(".compare-grid th[scope=col]").count()==2
    viewport(740,510)
    for sel in ["body","#sidebar","#work","#audit",".audit-content"]:
        assert page.eval_on_selector(sel,"e=>e.scrollWidth<=e.clientWidth+2"),sel
    receive(type="exit",id=5,message="会话已结束")
    assert page.locator(".compare-grid th[scope=col]").count()==1
    click("#rootTab")
    config(profiles)
    click("#manage")
    click(".entry.rdp")
    assert page.locator("#connectChecked").is_disabled()
    click("#checkAll")
    assert page.eval_on_selector("#bulk","e=>e.scrollWidth<=e.clientWidth+1")
    click("#connectChecked")
    click("#only")
    assert "2 / 7" in page.inner_text("#batchStep")
    page.keyboard.press("Escape")
    assert not visible("#modal")
    assert page.evaluate("sent.filter(m=>m.op==='start').length")==6
    assert not errors,errors


if __name__ == "__main__":
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        try:
            run(browser.new_page(offline=True))
            print("Offline checks passed")
        finally:
            browser.close()
