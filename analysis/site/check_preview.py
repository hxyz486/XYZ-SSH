"""Synthetic SSH-to-Chromium regression. Optional argv[1] points at the packaged core."""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
from test_transport import Lab
from test_site_preview import DATA, ROOT as WEBROOT


def check():
    with tempfile.TemporaryDirectory(prefix='hxy-preview-', ignore_cleanup_errors=True) as tmp:
        lab = Lab(Path(tmp) / 'server')
        core = [sys.argv[1]] if len(sys.argv) > 1 else [sys.executable, '-B', str(ROOT / 'bridge.py')]
        env = dict(os.environ, LOCALAPPDATA=tmp, APPDATA=tmp, USERPROFILE=tmp)
        events = queue.Queue()
        proc = None
        try:
            cfg = f'server {{listen 9443 ssl; root {WEBROOT}; index pages/home.htm;}}'.encode('utf-8')
            for path, raw in {**DATA, '/etc/nginx/conf.d/example.conf': cfg}.items():
                dest = lab.root / path.lstrip('/')
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(raw)
            proc = subprocess.Popen(core, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            def listen():
                for line in proc.stdout:
                    events.put(json.loads(line))
                events.put({'type': 'dead'})
            threading.Thread(target=listen, daemon=True).start()
            def send(op, **args):
                proc.stdin.write((json.dumps(dict(id=1, op=op, **args)) + '\n').encode())
                proc.stdin.flush()
            def get(kind):
                deadline = time.monotonic() + 24
                while time.monotonic() < deadline:
                    msg = events.get(timeout=24)
                    if msg['type'] == kind:
                        return msg
                    if msg['type'] == 'output':
                        send('ack')
                    if msg['type'] in ('dead', 'exit', 'analysisError', 'siteError'):
                        raise AssertionError(msg.get('message') or msg['type'])
                raise TimeoutError(kind)
            get('online')
            send('start', shell='ssh', profile=dict(host='127.0.0.1', port=lab.port, user='fixture'),
                 password=lab.password, cols=80, rows=25)
            assert get('trust')['fp'] == lab.key.fingerprint
            send('trust', accept=True)
            get('ready')
            report = get('analysisResult')['report']
            site = report['sites'][0]
            assert site['staticPreview'] and site['webUrls'] == ['https://127.0.0.1:9443/'], site
            assert site['service']['name'] == 'nginx.service'
            # The SSH stub accepts only metrics. A rejected status query must not change state.
            send('siteService', resultId=report['resultId'], index=0, action='status')
            assert get('siteServiceResult')['state'] == 'unknown'
            send('siteService', resultId=report['resultId'], index=0, action='start')
            assert '授权无效' in get('siteServiceResult')['message']
            send('sitePreview', resultId=report['resultId'], index=0)
            info = get('siteReady')
            assert info['assets'] == 4 and info['skipped'] == 0, info
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    page = browser.new_page()
                    page.set_default_timeout(4000)
                    bad = []
                    def restrict(route):
                        if route.request.url.startswith(info['url']):
                            route.continue_()
                        else:
                            bad.append(route.request.url)
                            route.abort()
                    page.route('**/*', restrict)
                    assert page.goto(info['url']).status == 200
                    assert page.title() == '示例'
                    assert page.locator('h1').inner_text() == '静态首页'
                    assert page.locator('h1').evaluate('node=>getComputedStyle(node).color') == 'rgb(13, 89, 37)'
                    assert page.locator('iframe,form,script').count() == 0
                    page.get_by_text('下一页').click()
                    assert page.get_by_text('home').is_visible()
                    assert not bad, bad
                finally:
                    browser.close()
            send('siteStop')
            get('siteStopped')
            print('PASS isolated SSH / HTML entry / CSS / navigation / script and origin restrictions / shutdown')
        finally:
            if proc:
                if proc.poll() is None:
                    proc.stdin.write(b'{"op":"quit"}\n')
                    proc.stdin.flush()
                    proc.wait(timeout=6)
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    stream.close()
            lab.close()


if __name__ == '__main__':
    check()
