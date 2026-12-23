from integration import *
import shutil
with tempfile.TemporaryDirectory(prefix="xyz-ui-",ignore_cleanup_errors=True) as tmp:
    home=Path(tmp)
    old=home/'FinalShell-RS'
    old.mkdir()
    lab=Lab(home/'sftp')
    populate(lab)
    second=Lab(home/'sftp-second')
    populate(second)
    (second.root/'etc/hostname').write_text("second-server\n",encoding="utf8")
    cfg=dict(font=15,theme="light",profiles=[dict(name="本地测试站",user="fixture",host="127.0.0.1",port=lab.port,group="演示分组",key="")],snippets=[])
    cfg['profiles'].append(dict(cfg['profiles'][0],name="本地测试二",port=second.port))
    data=json.dumps(cfg).encode("utf8")
    old_data=json.dumps(dict(profiles=[dict(name="不导入",host="invalid.test",port=22)])).encode("utf8")
    (old/'config.json').write_bytes(old_data)
    app=home/'XYZ-SSH'
    app.mkdir()
    (app/'config.json').write_bytes(data)
    env=dict(os.environ,APPDATA=tmp,LOCALAPPDATA=tmp,USERPROFILE=tmp,HXY_TEST_HOME=tmp,HXY_TEST_VALUE=lab.password,HXY_TEST_PIN=lab.key.fingerprint,WEBVIEW2_USER_DATA_FOLDER=str(home/'view'))
    env.update(HXY_TEST_SECOND=second.password,HXY_TEST_SECOND_PIN=second.key.fingerprint)
    try:
        p=subprocess.Popen([str(ROOT/'build/native-test/XYZ-SSH.exe')],env=env,cwd=tmp,creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            assert p.wait(42)==0
        except subprocess.TimeoutExpired:
            p.kill();p.wait();raise
        result=(home/'native-result.txt').read_text()
        if (home/'native.png').exists():shutil.copyfile(home/'native.png',ROOT/'build/native.png')
        if (home/'native-multi.png').exists():shutil.copyfile(home/'native-multi.png',ROOT/'build/native-multi.png')
        assert result=='ok',result
        import csv
        shutil.copyfile(home/'database-native.png',ROOT/'build/database-native.png')
        with (home/'records.csv').open(encoding='utf-8-sig',newline='') as f:
            rows=list(csv.DictReader(f))
        assert len(rows)==2 and 'password' not in rows[0] and 'qty' in rows[0]
        assert json.loads((home/'records.json').read_text(encoding='utf8'))==rows
        print('PASS WebView2 automatic site address, regex, hit location, table CSV and filtered JSON')
        assert (lab.root/'var/www/shop/notes.txt').read_text(encoding='utf8')=='临时草稿'
        assert '订单状态' in (second.root/'var/www/shop/notes.txt').read_text(encoding='utf8')
        assert lab.auth==["password"] and second.auth==["password"]
        assert (old/'config.json').read_bytes()==old_data
        assert lab.password not in (home/'XYZ-SSH/config.json').read_text(encoding="utf8")
        profiles=json.loads((app/'config.json').read_text(encoding="utf8"))["profiles"]
        assert [p["name"] for p in profiles]==["本地测试站","本地测试二"]
        assert all(p['protectedPassword'] and p['rememberPassword'] and 'hasPassword' not in p for p in profiles)
        assert len({p['profileId'] for p in profiles})==2
        assert [p['passwordHostKey'] for p in profiles]==[lab.key.fingerprint,second.key.fingerprint]
        assert second.password not in (app/'config.json').read_text(encoding="utf8")
        other,=(home/'分析数据'/f'本地测试二_127.0.0.1_{second.port}').glob("*/analysis.json")
        assert json.loads(other.read_text(encoding='utf8'))['server']['hostFingerprint']==second.key.fingerprint
        compare=(home/"comparison.json").read_text(encoding='utf8')
        md_compare=(home/"comparison.md").read_text(encoding='utf8')
        assert json.loads(compare)["format"]=="XYZ-SSH/compare/1"
        assert md_compare.startswith("# XYZ-SSH 多机对照")
        assert [x["port"] for x in json.loads(compare)["servers"]]==[lab.port,second.port]
        assert 'second-server' in md_compare and 'test-server' in md_compare
        assert all(token not in compare+md_compare for token in (lab.password,second.password,"XY_PRIVATE_MARKER"))
        print("PASS two simultaneous SSH sessions, independent fingerprints, comparison, separate archives and comparison export")
        snapshots=list((home/'分析数据'/f'本地测试站_127.0.0.1_{lab.port}').glob("*/analysis.json"))
        modes=set()
        for path in snapshots:
            raw=path.read_text(encoding="utf8")
            doc=json.loads(raw)
            index=json.loads((path.parent/"index.json").read_text(encoding="utf8"))
            log=json.loads((path.parent/"collection.json").read_text(encoding="utf8"))
            md=(path.parent/"report.md").read_text(encoding="utf8")
            assert log==doc["collection"] and "## 采集记录" in md
            assert index["key"]==path.parent.relative_to(home/'分析数据').as_posix()
            assert doc["server"]["hostFingerprint"]==lab.key.fingerprint
            assert not any(x in raw+md for x in (lab.password,"XY_PRIVATE_MARKER"))
            for filename,field in [("analysis.json","analysisSha256"),("collection.json","collectionSha256"),("report.md","markdownSha256")]:
                assert index[field].lower()==hashlib.sha256((path.parent/filename).read_bytes()).hexdigest()
            modes.add(doc["mode"])
        assert modes=={"quick","deep"},modes
        saved=(home/"evidence.json").read_text(encoding="utf8")
        markdown=(home/"evidence.md").read_text(encoding="utf8")
        report=json.loads(saved)
        assert report["format"]=="XYZ-SSH/3" and markdown.startswith("# XYZ-SSH 取证报告")
        assert report["reference"]=="样本验证" and "样本验证" in markdown
        assert report["server"]["hostFingerprint"]==lab.key.fingerprint
        assert report["server"]["peer"]==dict(host="127.0.0.1",port=lab.port)
        assert len(report["collection"]["stages"])>=6 and "## 采集记录" in markdown
        assert "questions" not in report and not any(x in markdown for x in ("考点","练习","数证杯"))
        assert "## 基础信息" in markdown and "6.5.1-test" in markdown and "8090" in markdown
        assert report["containers"][0]["ports"]==["8800 → 80/tcp"]
        assert '"preview"' not in saved
        assert not any(x in saved+markdown for x in (lab.password,'XY_PRIVATE_MARKER'))
        sample,=report["excerpts"]
        assert sample["page"]==1 and len(sample["records"])==2 and sample["readAt"]
        assert sample["records"][0]["values"]["qty"] in ("2","3")
        digest=hashlib.sha256((lab.root/sample["path"].lstrip("/")).read_bytes()).hexdigest()
        assert digest==sample['sourceSha256'] and digest in markdown
        print("PASS native WebView2 + XYZ-SSH settings + fingerprint + login + quick/deep archives + database + SFTP + saved JSON & Markdown")
        (home/'native-result.txt').unlink()
        env.pop("HXY_TEST_VALUE")
        env.pop("HXY_TEST_SECOND")
        env['HXY_TEST_RESTART']='1'
        subprocess.run([str(ROOT/'build/native-test/XYZ-SSH.exe')],env=env,cwd=tmp,
                       creationflags=subprocess.CREATE_NO_WINDOW,timeout=42,check=True)
        if (home/'saved-login.png').exists():shutil.copyfile(home/'saved-login.png',ROOT/'build/saved-login.png')
        result=(home/'native-result.txt').read_text()
        assert result=='ok',result
        assert lab.auth==['password']*3 and second.auth==['password']*2
        assert json.loads((app/'config.json').read_text(encoding='utf8'))['profiles']==[]
        print("PASS restart, failed replacement, two DPAPI logins, identity change, forget and bulk deletion")
    finally:
        if (home/'trace.txt').exists():print((home/'trace.txt').read_text()[:750])
        lab.close()
        second.close()
