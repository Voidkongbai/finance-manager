"""验证已安装 wheel 的生产依赖及真实 HTTP，结束必停进程，不留下常驻服务。"""
import argparse
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import secrets
import subprocess
import sys
import tempfile
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def main():
    root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser()
    parser.add_argument('--python', default=str(root / '.verify-venv/bin/python'))
    args = parser.parse_args()
    temp_root = root / '.smoke-tmp'
    temp_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=temp_root) as temporary:
        environment = {**os.environ, 'APP_MODE': 'production', 'DATABASE_PATH': str(Path(temporary) / 'smoke.sqlite3'), 'API_TOKEN': secrets.token_urlsafe(32)}
        # -I + 工作目录位于临时目录，避免意外从项目源码导入。
        process = subprocess.Popen([args.python, '-I', '-m', 'uvicorn', 'finance_manager.api:app', '--host', '127.0.0.1', '--port', '0', '--workers', '1', '--no-access-log'],
                                   cwd=temporary, env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        ready = Queue()
        def read_logs():
            for line in process.stdout:
                match = re.search(r'Uvicorn running on http://127\.0\.0\.1:(\d+)', line)
                if match:
                    ready.put(int(match.group(1)))
            ready.put(None)
        reader = Thread(target=read_logs, daemon=True)
        reader.start()
        try:
            try:
                port = ready.get(timeout=15)
            except Empty as exc:
                raise RuntimeError('临时 API 未在 15 秒内就绪') from exc
            if port is None:
                raise RuntimeError('临时 API 启动失败')
            base = f'http://127.0.0.1:{port}'
            with urlopen(base + '/health', timeout=5) as response:
                assert json.load(response)['status'] == 'ok'
            for asset in ('/', '/static/app.js', '/static/app.css'):
                with urlopen(base + asset, timeout=5) as response:
                    assert response.status == 200
                    assert len(response.read()) > 1000
            try:
                urlopen(base + '/api/ledgers', timeout=5)
                raise AssertionError('缺失认证未被拒绝')
            except HTTPError as exc:
                assert exc.code == 401
            request = Request(base + '/api/ledgers', data=json.dumps({'name': '安装包合成验证'}).encode(),
                              headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + environment['API_TOKEN']})
            with urlopen(request, timeout=5) as response:
                assert response.status == 201
                assert json.load(response)['currency'] == 'CNY'
            report = {'installed_wheel_production_http': 'passed', 'health': 200, 'unauthorized': 401, 'authenticated_create_ledger': 201, 'ui_shell_and_static_assets': 'passed'}
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            reader.join(timeout=2)
            process.stdout.close()
        report['server_exit_code'] = process.returncode
        report['server_stopped'] = process.poll() is not None
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
