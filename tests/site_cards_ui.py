"""Website account summaries and evidence attribution. Only synthetic IPC responses."""
from playwright.sync_api import sync_playwright
from ui import build, profiles


def run(page):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(3200)
    page.add_init_script("window.sent=[]; window.ipc={postMessage:v=>sent.push(JSON.parse(v))}")
    page.goto((build / "index.html").as_uri())

    def emit(event, **fields):
        page.evaluate("m=>window.receive(m)", dict(type=event, id=1, **fields))
        assert not errors, errors

    def click(selector):
        page.locator(selector).first.click()

    def last(op):
        return page.evaluate("op=>sent.findLast(m=>m.op===op)", op)

    def count():
        return page.evaluate("sent.filter(m=>m.op==='dbWork'&&m.action==='cards').length")

    def tab(view):
        click("[data-view=" + view + "]")

    emit("config", original=True, config=dict(profiles=profiles, snippets=[], font=15, theme="light"))
    click(".entry .connect")
    click("#go")
    emit("ready")
    site = dict(name="shop", root="/var/www/shop", entry="/var/www/shop/index.php", server="Nginx",
                ports="8080", status="入口可见", advice="复核配置", path="/etc/nginx/shop.conf")
    event = dict(group="日志与活动", category="accountAudit", title="短时多次登录失败", status="待复核",
                 value="审计样本乙", path="/var/log/audit.log", basis="同一标识短时多次登录失败。")
    algorithms = [
        dict(kind="算法", title="bcrypt", value="3.1", path="/var/www/shop/Gemfile.lock",
             basis="测试依赖版本", level="依赖"),
        dict(kind="算法", title="SHA-256", value="摘要", path="/var/www/shop2/test.php",
             basis="第 8 行 · 静态标记", level="线索"),
    ]
    table = dict(name="users", cols=["id", "username", "role_id", "admin", "status"], hiddenCols=[],
                 rows=55, preview=[], path="", note="")
    source = dict(name="shop.db", engine="SQLite", path="/var/www/shop/shop.db", sourceSha256="a" * 64,
                  tables=[table, dict(table, name="store_admin", rows=0), dict(table, name="admin_log")])
    report = dict(name="本地演示", root="/", timestamp="2026-01-01T00:00:00Z", mode="deep",
                  format="XYZ-SSH/3", readBytes=512, folders=2, checked=2, warnings=[], containers=[],
                  databases=[source], resultId="a" * 32,
                  sites=[site, dict(site, name="other", root="/srv/other", entry="/srv/other/index.php")],
                  items=algorithms, basicInfo=[event])
    emit("analysisResult", report=report)
    assert count()==1 and "审计样本乙" in page.inner_text(".web-summary")
    tab("sites")
    page.wait_for_function("sent.some(m=>m.op==='dbWork'&&m.action==='cards')")
    task = last("dbWork")
    assert task["source"] == 0 and task["resultId"] == report["resultId"] and task["indices"] == [0]
    assert "0 条" in page.inner_text(".role-panel") and "admin_log" not in page.inner_text(".role-panel")
    card = dict(index=0, rows=[
        dict(name="示例甲", role="role_id=3", admin="admin=0", state="status=1"),
        dict(name="<b>演示名</b>", role="role_id=5", admin="admin=1", state="status=0", extra="DO-NOT-RENDER"),
    ], scanned=50, more=True)
    emit("dbWorkDone", requestId=task["requestId"] + 1, result=dict(cards=[card]))
    assert "示例甲" not in page.inner_text(".role-panel")
    emit("dbWorkDone", requestId=task["requestId"], result=dict(cards=[card]))
    page.locator(".account-sample").wait_for()
    page.get_by_text("查看账号与分析依据", exact=True).click()
    assert page.eval_on_selector(".audit-content", "e=>e.scrollTop>0")
    assert page.locator(".account-sample tbody tr").count() == 2
    assert not page.locator(".account-sample b").count()
    assert "DO-NOT-RENDER" not in page.inner_text("#audit")
    assert "admin=0" in page.inner_text(".account-sample") and "读取 50 条" in page.inner_text(".role-panel")
    tab("overview")
    assert "示例甲" in page.inner_text(".web-summary")
    page.locator(".web-summary").get_by_role("button",name="账号与角色",exact=True).click()
    assert page.is_visible("[data-view=accounts].chosen")
    for section in ["sites", "accounts"]:
        tab(section)
        assert count() == 1
        assert page.locator('[data-group="登录事件复核"]').count() == 1
        assert "审计样本乙" in page.inner_text(".fact-value")
        assert "测试依赖版本" in page.inner_text(".site-algorithms")
        assert "位于 shop 的站点目录" in page.locator(".site-algorithms .finding").first.inner_text()
        assert "站点归属待核对" in page.locator(".site-algorithms .finding").last.inner_text()
        page.fill(".audit-filter input", "示例甲")
        assert page.locator(".account-sample tbody tr").count() == 1
        assert "role_id=3" in page.inner_text(".account-sample") and "role_id=5" not in page.inner_text(".account-sample")
        page.fill(".audit-filter input", "sha-256")
        assert page.locator(".site-algorithms .finding").count() == 1
        assert not page.locator(".role-entry").count()
        page.fill(".audit-filter input", "")
        for width in [1280, 740]:
            page.set_viewport_size({"width": width, "height": 580})
            assert page.eval_on_selector(".audit-content", "e=>e.scrollWidth<=e.clientWidth+2")

    # An offline archive must only use the projected sample. No live IPC is needed.
    archive = last("archive")["report"]
    assert archive["format"] == "XYZ-SSH/3"
    archive["format"] = "HXY-SSH/3"  # Before the rename, still readable offline.
    archived = archive["databases"][0]["tables"][0]
    archived.update(preview=[dict(username="离线样本", role_id=4, admin=False, status="enabled",
                                  extra="DO-NOT-RENDER")])
    click("#archives")
    emit("archiveList", requestId=last("archiveList")["requestId"], path="fixture",
         items=[dict(name=report["name"], host="192.0.2.10", port=22, root="/", mode="deep",
                     timestamp=report["timestamp"], key="server/1")])
    click(".history-item")
    emit("archiveRead", requestId=last("archiveRead")["requestId"], key="server/1", path="fixture", report=archive)
    tab("accounts")
    assert count() == 1 and "离线样本" in page.inner_text(".account-sample")
    assert "admin=false" in page.inner_text(".account-sample")
    assert "示例甲" not in page.inner_text("#audit") and "DO-NOT-RENDER" not in page.inner_text("#audit")
    assert not errors, errors
    print("PASS website cards, event provenance, algorithm scope, sample lookup, narrow layout and offline isolation")


if __name__ == "__main__":
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            run(browser.new_page(offline=True))
        finally:
            browser.close()
