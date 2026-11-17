# 历史仅后端/Token版脚本，不适用于0.2账号认证；本次不执行Docker。
"""Docker 分阶段验收，仅使用专属临时卷与合成数据；不轮询、不操作正式实例。"""
import argparse
import json
import os
from pathlib import Path
import subprocess
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / '.docker-review'
ENV = {**os.environ, 'API_TOKEN': 'review-synthetic-token-not-for-production-12345678'}
COMPOSE = ['docker', 'compose', '-p', 'finance-manager-review', '-f', str(ROOT / 'compose.yaml'), '-f', str(STATE / 'override.yaml')]


def run(args):
    result = subprocess.run(args, env=ENV, cwd=ROOT, capture_output=True, text=True, timeout=60)
    if result.returncode:
        raise RuntimeError(result.stderr or result.stdout)
    return result.stdout.strip()


def compose(*args):
    return run([*COMPOSE, *args])


def state():
    return json.loads((STATE / 'state.json').read_text())


def save(data):
    (STATE / 'state.json').write_text(json.dumps(data, ensure_ascii=False, indent=2))


def http(path, data=None, *, authenticated=True, content_type='application/json'):
    port = compose('port', 'api', '8000').rsplit(':', 1)[1]
    headers = {'Content-Type': content_type}
    if authenticated:
        headers['Authorization'] = 'Bearer ' + ENV['API_TOKEN']
    body = json.dumps(data).encode() if isinstance(data, dict) else data
    with urlopen(Request(f'http://127.0.0.1:{port}' + path, data=body, headers=headers), timeout=10) as response:
        payload = response.read()
        return json.loads(payload) if 'json' in response.headers.get('Content-Type', '') else payload


def upload(root, content, dry_run):
    boundary = 'finance-manager-docker-review-boundary'
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="review.xlsx"\r\n'
            'Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n').encode()
    body += content + f'\r\n--{boundary}--\r\n'.encode()
    return http(root + '/excel/import?dry_run=' + str(dry_run).lower(), body,
                content_type='multipart/form-data; boundary=' + boundary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['start', 'exercise', 'restart', 'verify-restart', 'restore', 'verify-restore', 'cleanup'])
    phase = parser.parse_args().phase
    if phase == 'start':
        STATE.mkdir(exist_ok=True)
        if (STATE / 'state.json').exists():
            raise RuntimeError('已有验收状态；先检查并 cleanup，禁止覆盖')
        (STATE / 'override.yaml').write_text('services:\n  api:\n    image: finance-manager:review\n    ports: !override\n      - "127.0.0.1::8000"\n')
        compose('config', '--quiet')
        if compose('ps', '--all', '--quiet') or run(['docker', 'volume', 'ls', '--filter',
                'label=com.docker.compose.project=finance-manager-review', '--quiet']):
            raise RuntimeError('已存在同名测试资源，拒绝使用或覆盖')
        save({'phase': 'starting'})
        compose('up', '-d', '--no-build', '--pull', 'never')
    elif phase == 'exercise':
        assert http('/health')['status'] == 'ok'
        try:
            http('/api/ledgers', authenticated=False)
            raise AssertionError('无凭据请求未被拒绝')
        except HTTPError as exc:
            assert exc.code == 401
        assert http('/api/ledgers') == []
        book = http('/api/ledgers', {'name': 'Docker 合成验收'})
        root = '/api/ledgers/' + book['id']
        content = (ROOT / 'examples/example.xlsx').read_bytes()
        assert upload(root, content, True)['committed'] is False
        assert http(root + '/accounts') == []
        assert upload(root, content, False)['counts']['transactions']['inserted'] == 4
        assert upload(root, content, False)['counts']['transactions']['skipped'] == 4
        assert http(root + '/balances')['net_balance'] == '1260.00'
        assert http(root + '/statistics')['total']['net_expense'] == '40.00'
        second = http('/api/ledgers', {'name': 'Docker Excel 往返'})
        second_root = '/api/ledgers/' + second['id']
        assert upload(second_root, http(root + '/excel/export'), False)['committed'] is True
        assert http(second_root + '/balances')['net_balance'] == '1260.00'
        compose('exec', '-T', 'api', 'python', '-m', 'finance_manager.admin', 'backup', '/app/backups/review.sqlite3')
        http('/api/ledgers', {'name': '备份后新增，恢复应移除'})
        assert len(http('/api/ledgers')) == 3
        container = compose('ps', '-q', 'api')
        config = json.loads(run(['docker', 'inspect', container]))[0]
        assert config['Config']['User'] == '10001:10001'
        assert config['HostConfig']['ReadonlyRootfs'] is True
        save({'phase': 'exercised', 'root': root, 'uid': '10001:10001', 'readonly_root': True,
              'http_auth': 'passed', 'excel_roundtrip': 'passed', 'backup': 'passed'})
    elif phase == 'restart':
        compose('up', '-d', '--no-build', '--pull', 'never', '--force-recreate')
    elif phase == 'verify-restart':
        data = state()
        assert len(http('/api/ledgers')) == 3
        assert http(data['root'] + '/balances')['net_balance'] == '1260.00'
        data['persistent_volume_recreate'] = 'passed'
        save(data)
    elif phase == 'restore':
        compose('stop', 'api')
        compose('run', '--rm', '--no-deps', 'api', 'python', '-m', 'finance_manager.admin',
                'restore', '/app/backups/review.sqlite3', '--confirm-stopped')
        compose('up', '-d', '--no-build', '--pull', 'never')
    elif phase == 'verify-restore':
        data = state()
        assert len(http('/api/ledgers')) == 2
        assert http(data['root'] + '/balances')['net_balance'] == '1260.00'
        data['offline_restore'] = 'passed'
        data['phase'] = 'verified'
        save(data)
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        if not (STATE / 'state.json').exists():
            raise RuntimeError('无本次验收状态，拒绝删除资源')
        compose('down', '--volumes', '--remove-orphans')
        data = state()
        data['cleanup'] = 'temporary containers, network and volumes removed'
        (ROOT / 'docker-review-results.json').write_text(json.dumps(data, ensure_ascii=False, indent=2))
        (STATE / 'state.json').unlink()
        (STATE / 'override.yaml').unlink()
        STATE.rmdir()
    print(f'{phase}: passed')


if __name__ == '__main__':
    main()
