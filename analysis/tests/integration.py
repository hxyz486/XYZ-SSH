"""End-to-end bridge and SSH regression in an isolated loopback lab."""
from pathlib import Path
import os, sys, json, time, base64, queue, threading, subprocess, tempfile, sqlite3, zipfile, hashlib
from test_transport import Lab
ROOT=Path(__file__).resolve().parents[2]
EXE=ROOT/"build/release/XYZ-Core/XYZ-Core.exe"
def populate(lab):
    for path,content in {
        "usr/lib/os-release":'NAME=Linux\nPRETTY_NAME="Linux Test"\n',
        "etc/nginx/conf.d/site.conf":"server { listen 8090; server_name local.test; root /var/www/shop/public; index index.php; }",
        "etc/hostname":"test-server\n",
        "etc/timezone":"Asia/Shanghai\n",
        "etc/ssh/sshd_config":"# Port 23\nPort 8022\nMatch User fixture\n  Port 8100\n",
        "proc/sys/kernel/osrelease":"6.5.1-test\n",
        "proc/uptime":"94600.44 193821.01\n",
        "proc/stat":"cpu  1 2 3 4\nbtime 1704067200\n",
        "proc/meminfo":"MemTotal: 4194304 kB\nMemAvailable: 1048576 kB\n",
        "proc/cpuinfo":"model name : Synthetic CPU\n",
        "var/lib/docker/containers/abc/hostconfig.json":'{"NetworkMode":"bridge","PortBindings":{"80/tcp":[{"HostPort":"8800"}]}}',
        "var/www/shop/public/index.php":"<?php echo 'OK';",
        "var/www/shop/thinkphp/base.php":"define('THINK_VERSION', '5.0.24');",
        "var/www/shop/lib.php":"<?php $result=hash_hmac('sha256',$a,$b);echo md5($a);",
        "var/www/shop/notes.txt":"示例文档\n订单状态待核对\n",
        "var/www/shop/.env":"DO_NOT_REPORT=XY_PRIVATE_MARKER",
        "var/www/shop/package.json":'{"dependencies":{"vue":"^3.5.0"}}',
        "var/www/shop/order.sql":"CREATE TABLE "+chr(96)+"order_items"+chr(96)+" (qty INT, status INT);\nINSERT INTO order_items (qty,status) VALUES (2,1),(3,0);\n",
        "var/www/shop/database.php":"<?php // XY_PRIVATE_MARKER",
        "var/lib/docker/containers/abc/config.v2.json":'{"Name":"/web","Config":{"Image":"nginx:1.2","Env":["XY_PRIVATE_MARKER"]}}'
    }.items():
        p=lab.root/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(content,encoding="utf-8")
    with zipfile.ZipFile(lab.root/'var/www/shop/test.jar','w') as arc:
        arc.writestr("BOOT-INF/lib/spring-boot-2.7.0.jar",b"")
        arc.writestr("BOOT-INF/classes/App.class",b"\x01\x00\x03AES")
    db=sqlite3.connect(lab.root/'var/www/shop/order.db')
    with db:
        db.execute("CREATE TABLE orders(qty INTEGER,status TEXT, password TEXT)")
        db.executemany('INSERT INTO orders VALUES(?,?,?)',[(3,'done','XY_PRIVATE_MARKER'),(4,'pending',None)])
    db.close()
def test(executable):
    with tempfile.TemporaryDirectory(prefix="xyz-loop-",ignore_cleanup_errors=True) as tmp:
        lab=Lab(Path(tmp)/'server')
        populate(lab)
        cmd=[sys.executable, str(executable)] if executable.suffix=='.py' else [str(executable)]
        proc=subprocess.Popen(cmd,cwd=tmp,env=dict(os.environ,LOCALAPPDATA=tmp,USERPROFILE=tmp,APPDATA=tmp),stdout=subprocess.PIPE,stdin=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW)
        items=queue.Queue()
        def listen():
            for line in proc.stdout:items.put(json.loads(line))
        threading.Thread(target=listen,daemon=True).start()
        def send(op,id=1,**kw):
            b=(json.dumps(dict(op=op,id=id,**kw))+"\n").encode("utf8")
            proc.stdin.write(b);proc.stdin.flush()
        def get(kind,id=1,timeout=20):
            seen=[]
            end=time.monotonic()+timeout
            while end>time.monotonic():
                try:m=items.get(timeout=.5)
                except queue.Empty:
                    if proc.poll() is not None:raise RuntimeError(proc.stderr.read()[-500:])
                    continue
                assert lab.password not in str(m)
                assert "XY_PRIVATE_MARKER" not in str(m)
                if m.get("type")=="output":send("ack",id=m["id"])
                seen.append(m["type"])
                if m["type"]==kind and m.get("id",id)==id:return m
                if m["type"]=="dbWorkError" and kind=="dbWorkDone":raise RuntimeError(m["message"])
                if m["type"]=="exit" and m["id"]==id:raise RuntimeError(m["message"])
                if m["type"]=="analysisError" and kind=="analysisResult":raise RuntimeError(m["message"])
            raise RuntimeError((kind,seen[-20:]))
        try:
            get('online')
            profile=dict(name='测试站',host='127.0.0.1',port=lab.port,user='fixture',key='')
            send('start',shell="ssh",profile=profile,password=lab.password,cols=90,rows=25)
            assert get("trust")["fp"]==lab.key.fingerprint
            send("trust",accept=True)
            assert get("ready")["hostFingerprint"]==lab.key.fingerprint
            quick=get("analysisResult")["report"]
            print('Quick',[x['title'] for x in quick['items']],quick['warnings'])
            assert quick['sites'][0]['entry']=='/var/www/shop/public/index.php',quick['sites']
            assert quick['sites'][0]['webUrls']==['http://127.0.0.1:8090/']
            assert {d['name'] for d in quick['databases']}=={'order.db','order.sql'}
            assert {'Spring Boot','ThinkPHP','Vue','web'} <= {x['title'] for x in quick['items']}
            assert quick['mode']=='quick'
            assert not quick['warnings'] and 'questions' not in quick
            assert quick['sshPeer']==dict(host='127.0.0.1',port=lab.port)
            stats={x['title']:x['value'] for x in quick['basicInfo']}
            assert stats['内核版本']=='6.5.1-test' and stats['sshd 配置']=='8022'
            assert stats['最近开机']=='2024-01-01 08:00:00 北京时间'
            assert stats['运行时间']=='1 天 2 小时 16 分钟'
            assert stats['主机名']=='test-server' and stats['系统时区']=='Asia/Shanghai'
            assert stats['处理器']=='Synthetic CPU' and stats['内存']=='4.00 GiB · 可用 1.00 GiB'
            assert stats['local.test · Nginx']=='8090'
            assert quick['containers'][0]['ports']==['8800 → 80/tcp']
            assert sum(x['readBytes'] for x in quick['collection']['stages'])==quick['readBytes']
            send('files',action='list',path='/var/www/shop',name='')
            assert len(get('listing')['items'])>=7
            sample='/var/www/shop/notes.txt'
            check=lab.root/sample.lstrip('/')
            for n,action,term in [(1,'name','notes'),(2,'content','订单状态'),(3,'hash','')]:
                send('fileInspect',requestId=n,action=action,path=sample if n==3 else '/var/www/shop',query=term)
                m=get('fileInspectResult')
                assert m['requestId']==n
                info=m['result']
                if n==3:assert info['hashes']['SHA-256']==hashlib.sha256(check.read_bytes()).hexdigest().upper()
                else:
                    assert [row['path'] for row in info['items']]==[sample]
                    if n==2:assert info['items'][0]['line']==2
            send('files',action='preview',path=sample)
            preview=get('filePreview')
            assert preview['editable'] and preview['text'].endswith('订单状态待核对\n')
            send('files',action='saveText',path=sample,sha256=preview['sha256'],text='核对完成\n')
            assert get('filePreview')['saved'] and check.read_text(encoding='utf8')=='核对完成\n'
            send('files',action='saveText',path=sample,sha256=preview['sha256'],text='过期草稿')
            assert get('fileError')['message'] and check.read_text(encoding='utf8')=='核对完成\n'
            print('PASS SFTP search by name/content, file digests, editable preview and stale revision rejection')
            send('input',data='终端并发')
            assert '终端并发'.encode() in base64.b64decode(get('output')['data'])
            send('analyze',root='/var/www/shop',deep=True)
            deep=get('analysisResult')['report']
            print('Deep',[x['title'] for x in deep['items']],[(x["name"],len(x["tables"])) for x in deep["databases"]],deep['warnings'])
            assert {'AES','MD5','HMAC'} <= {x['title'] for x in deep['items']}
            assert all(db['tables'][0]['rows']==2 for db in deep['databases'])
            assert len(deep['databases'])==2
            assert not any(x['group']=='系统与连接' for x in deep['basicInfo'])
            assert not deep['containers']
            for n,source in enumerate(deep['databases']):
                src=lab.root/source["path"].lstrip("/")
                digest=hashlib.sha256(src.read_bytes()).hexdigest()
                assert source['sourceSha256']==digest
                args=dict(resultId=deep['resultId'],source=n,index=0,page=0,requestId=100+n)
                send('dbFilePage',**args)
                reply=get('dbFileRows')
                data=reply['data']
                assert reply['requestId']==100+n and data['sourceSha256']==digest and data['readAt']
                assert len(data['preview'])==2 and 'qty' in data['cols'] and not data['more'], data['note']
                send('dbWork',**args,action='search',query='^[234]$',regex=True)
                match=get('dbWorkDone')['result']
                assert match['count']==2 and match['scanned']==2 and match['hits'][0]['column']=='qty'
                dest=Path(tmp)/f'rows-{n}.json'
                send('dbWork',**args,action='export',localPath=str(dest),filtered=True,query='3')
                assert get('dbWorkDone')['result']['count']==1
                saved=json.loads(dest.read_text('utf8'))
                assert saved[0]['qty']=='3' and 'password' not in saved[0]
                send('dbWork',**args,action='export',localPath=str(dest))
                assert get('dbWorkError')['requestId']==args['requestId']
                send('dbWork',**args,action='search',query='(',regex=True)
                assert '正则' in get('dbWorkError')['message']
                if source['engine']=='SQLite':
                    assert data['hiddenCols']==['password'] and data['preview'][0]['status']=='done'
                    assert data['preview'][0]['qty']=='3'
                else:
                    assert data['preview'][0]['qty']=='2'
                    # Another writer changes the fixture. Ordinary paging stays on
                    # the same snapshot. Refresh must refuse to mix the two files.
                    with src.open('ab') as f:f.write(b'\n-- changed\n')
                    send('dbFilePage',**args)
                    again=get('dbFileRows')['data']
                    assert again['capturedAt']==data['capturedAt']
                    send('dbFilePage',**args,refresh=True)
                    assert '不一致' in get('dbFileError')['message']
                    send('dbWork',**args,action='search',query='x')
                    assert '快照' in get('dbWorkError')['message']
            send('dbFilePage',requestId=204,resultId='invalid-report',source=0,index=0,page=0)
            assert get('dbFileError')['requestId']==204
            send('dbFilePage',requestId=205,resultId=deep['resultId'],source=-1,index=0,page=0)
            assert get('dbFileError')['requestId']==205
            send('dbFileCancel')
            print("PASS SQLite + SQL file pages, provenance, invalid selectors and changed-file detection")
            from test_physical_preview import fixture,BASE
            for name,content in fixture().items():
                if not name.startswith('/var/opt/gitlab/postgresql/'):continue
                file=lab.root/name.lstrip('/')
                file.parent.mkdir(parents=True,exist_ok=True)
                file.write_bytes(content)
            send('analyze',root=BASE.split('/base/')[0],deep=True)
            scoped=get('analysisResult')['report']
            assert scoped['databases'][0]['tables'][0]['physicalPreview']
            selection=dict(resultId=scoped['resultId'],source=0,index=0,page=0,requestId=206)
            send('dbFilePage',**selection)
            result=get('dbFileRows')['data']
            assert result['preview']==[dict(qty='42')] and result['hiddenCols']==['password']
            send('dbWork',**selection,action='search',query='42',digest=result['sourceSha256'])
            assert get('dbWorkDone')['result']['hits'][0]['digest']==result['sourceSha256']
            send('dbWork',**selection,action='search',query='42',digest='0'*64)
            assert '变化' in get('dbWorkError')['message']
            send('dbFilePage',**dict(selection,page=1))
            assert get('dbFileError')['requestId']==206
            print('PASS physical PostgreSQL fixture through SSH, field mapping and sample limits')
            assert lab.auth==['password']
            send('analyze',root='/var/lib/docker/containers/abc',deep=True)
            only=get('analysisResult')['report']
            assert only['containers'][0]['ports']==['8800 → 80/tcp'] and not only['sites']
            assert {x['group'] for x in only['basicInfo']}=={'服务端口'}
            send('analyze',root='/var/lib/docker/containers/abc/config.v2.json',deep=True)
            file=get('analysisResult')['report']
            assert file['containers'][0]['ports']==[] and not file['containers'][0]['hostPath']
            print('PASS Docker folder vs. selected single file scope')
            send('analyze',root='/',deep=True)
            get('analysisStart')
            send('stopAnalysis')
            get('analysisStopped')
            send('stats')
            assert get('stats')['data'][2]==2000
            send('dbConnect',engine='mysql',database='demo',user='readonly',password='temporary',port=3306)
            assert '无法' in get('dbError')['message']
            send('close')
            for id,shell in [(2,"cmd"),(3,"ps")]:
                send('start',id=id,shell=shell,cols=85,rows=22)
                get('ready',id)
                assert get("output",id)["data"]
                send('close',id)
            send('quit')
            assert proc.wait(8)==0
            print("PASS packaged SSH + analysis + SFTP + cancellation + stats + denied DB + local terminals")
        finally:
            if proc.poll() is None:proc.kill();proc.wait()
            lab.close()
if __name__=="__main__":
    test(Path(sys.argv[1]).resolve() if len(sys.argv)>1 else EXE)
