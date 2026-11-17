"""临时验证真实Vite代理、Cookie和CSRF；独立合成库，结束关闭整个进程组。"""
from contextlib import contextmanager
from http.cookiejar import CookieJar
import json,os,secrets,signal,socket,subprocess,tempfile
from pathlib import Path
from queue import Queue,Empty
from threading import Thread
from urllib.error import HTTPError
from urllib.request import build_opener,HTTPCookieProcessor,Request,urlopen

ROOT=Path(__file__).resolve().parent.parent

@contextmanager
def server(command,env,ready_text):
    process=subprocess.Popen(command,cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,start_new_session=True)
    ready=Queue()
    def read():
        for line in process.stdout:
            if ready_text in line:ready.put(True)
        ready.put(False)
    thread=Thread(target=read,daemon=True);thread.start()
    try:
        try:started=ready.get(timeout=20)
        except Empty as exc:raise RuntimeError('开发代理测试服务未就绪') from exc
        assert started,'开发代理测试启动失败'
        yield process
    finally:
        try:os.killpg(process.pid,signal.SIGTERM)
        except ProcessLookupError:pass
        try:process.wait(timeout=10)
        except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);process.wait(timeout=5)
        thread.join(timeout=2);process.stdout.close()


def main():
    import sys
    sys.path.insert(0,str(ROOT/'backend/src'))
    from finance_manager import db,security
    for port in (8000,5173):
        with socket.socket() as sock:sock.bind(('127.0.0.1',port))
    folder=ROOT/'runtime/dev-proxy';folder.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as temporary:
        path=str(Path(temporary)/'proxy.sqlite3');db.initialize(path)
        password=secrets.token_urlsafe(24);security.create_user(path,'proxy-user',password)
        origin='http://127.0.0.1:5173'
        env={**os.environ,'PYTHONPATH':str(ROOT/'backend/src'),'APP_MODE':'development','APP_ORIGIN':origin,'DATABASE_PATH':path}
        api=[str(ROOT/'.venv/bin/python'),'-m','uvicorn','finance_manager.api:app','--host','127.0.0.1','--port','8000','--no-access-log','--no-proxy-headers']
        with server(api,env,'Uvicorn running on'),server(['npm','--prefix','frontend','run','dev'],env,'Local:'):
            with urlopen(origin+'/static/',timeout=5) as response:assert '账与本' in response.read().decode()
            opener=build_opener(HTTPCookieProcessor(CookieJar()))
            with opener.open(origin+'/api/auth/csrf',timeout=5) as response:csrf=json.load(response)['csrf_token']
            def post(path,data,token,site=origin):
                request=Request(origin+path,data=json.dumps(data).encode(),headers={'Content-Type':'application/json','Origin':site,'X-CSRF-Token':token})
                with opener.open(request,timeout=5) as response:return response.status,json.load(response)
            status,session=post('/api/auth/login',{'username':'proxy-user','password':password},csrf);assert status==200
            status,book=post('/api/ledgers',{'name':'开发代理合成账本'},session['csrf_token']);assert status==201
            assert book['owner_user_id']==session['user']['id']
            try:post('/api/ledgers',{'name':'跨域拒绝'},session['csrf_token'],'https://evil.invalid');raise AssertionError('必须拒绝跨源')
            except HTTPError as error:assert error.code==403
            post('/api/auth/logout',{},session['csrf_token'])
    for port in (8000,5173):
        with socket.socket() as sock:
            assert sock.connect_ex(('127.0.0.1',port))!=0,'测试服务必须停止'
    print(json.dumps({'vite_ui':200,'proxy_real_cookie_login':200,'csrf_private_ledger':201,'cross_origin_rejected':403,'temporary_services_stopped':True},ensure_ascii=False,indent=2))

if __name__=='__main__':main()
