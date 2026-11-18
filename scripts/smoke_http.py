"""在已安装wheel中创建随机合成用户，验证实际Cookie/CSRF/静态资源并停服务。"""
import argparse
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
from queue import Queue, Empty
import re
import secrets
import socket
import subprocess
import tempfile
from threading import Thread
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen


def main():
    root=Path(__file__).resolve().parent.parent
    parser=argparse.ArgumentParser();parser.add_argument('--python',default=str(root/'.verify-venv/bin/python'));args=parser.parse_args()
    folder=root/'runtime'/'package-smoke';folder.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        path=Path(temp)/'smoke.sqlite3';password=secrets.token_urlsafe(24)
        bootstrap="import sys;from finance_manager import db,security;db.initialize(sys.argv[1]);security.create_user(sys.argv[1],'smoke-user',sys.stdin.read())"
        subprocess.run([args.python,'-I','-c',bootstrap,str(path)],input=password,text=True,capture_output=True,check=True)
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        base=f'http://127.0.0.1:{port}'
        env={**os.environ,'DATABASE_PATH':str(path),'APP_MODE':'development','APP_ORIGIN':base}
        process=subprocess.Popen([args.python,'-I','-m','uvicorn','finance_manager.api:app','--host','127.0.0.1','--port',str(port),'--workers','1','--no-access-log','--no-proxy-headers'],cwd=temp,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
        ready=Queue()
        def watch():
            for line in process.stdout:
                if 'Uvicorn running on' in line:ready.put(True)
            ready.put(False)
        reader=Thread(target=watch,daemon=True);reader.start()
        try:
            try:started=ready.get(timeout=15)
            except Empty as exc:raise RuntimeError('安装包临时服务未就绪') from exc
            assert started,'安装包启动失败'
            expected_version = int(subprocess.check_output(
                [args.python, '-I', '-c', 'from finance_manager.db import SCHEMA_VERSION; print(SCHEMA_VERSION)'],
                text=True,
            ))
            with urlopen(base+'/health',timeout=5) as response:assert json.load(response)['schema_version']==expected_version
            with urlopen(base+'/',timeout=5) as response:html=response.read().decode();assert '账与本' in html
            paths=re.findall(r'(?:src|href)="(/static/[^\"]+)"',html);assert len(paths)>=2
            for asset in paths:
                with urlopen(base+asset,timeout=5) as response:assert response.status==200 and len(response.read())>100
            try:urlopen(base+'/api/ledgers',timeout=5);raise AssertionError('匿名请求不应成功')
            except HTTPError as error:assert error.code==401
            opener=build_opener(HTTPCookieProcessor(CookieJar()))
            def get(path):
                with opener.open(base+path,timeout=5) as response:return json.load(response)
            def post(path,data,csrf):
                request=Request(base+path,data=json.dumps(data).encode(),headers={'Content-Type':'application/json','Origin':base,'X-CSRF-Token':csrf})
                with opener.open(request,timeout=5) as response:return response.status,json.load(response)
            pre=get('/api/auth/csrf');status,session=post('/api/auth/login',{'username':'smoke-user','password':password},pre['csrf_token']);assert status==200
            status,book=post('/api/ledgers',{'name':'安装包合成验证'},session['csrf_token']);assert status==201
            assert book['owner_user_id']==session['user']['id']
            post('/api/auth/logout',{},session['csrf_token'])
            try:get('/api/ledgers');raise AssertionError('退出后不应成功')
            except HTTPError as error:assert error.code==401
            report={'installed_wheel':'passed','ui_root_and_assets':'passed','schema_version':expected_version,'anonymous':401,'real_cookie_login':200,'csrf_create_private_ledger':201,'logout_revocation':401}
        finally:
            process.terminate()
            try:process.wait(timeout=10)
            except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
            reader.join(timeout=2);process.stdout.close()
        report.update(server_exit_code=process.returncode,server_stopped=process.poll() is not None)
        print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
