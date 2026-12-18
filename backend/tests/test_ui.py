import re
from pathlib import Path
from typing import get_args

from fastapi.testclient import TestClient
from finance_manager.api import create_app
from finance_manager.models import CategoryIcon


def test_category_icon_keys_match_api():
    frontend_icons = Path(__file__).resolve().parents[2] / 'frontend/src/utils/category-icons.ts'
    keys = re.findall(
        r"\bkey:\s*['\"]([a-z][a-z0-9_]*)['\"]", frontend_icons.read_text(encoding='utf-8'),
    )
    assert len(keys) == len(set(keys))
    assert set(keys) == set(get_args(CategoryIcon))


def test_ui_shell_assets_and_security(client):
    response = client.get('/')
    assert response.status_code == 200
    assert response.headers['content-type'].startswith('text/html')
    assert '账与本' in response.text
    assert 'no-store' in response.headers['cache-control']
    assert "script-src 'self'" in response.headers['content-security-policy']
    assert 'frame-ancestors' in response.headers['content-security-policy']
    paths = re.findall(r'(?:src|href)="(/static/[^\"]+)"', response.text)
    assert any(path.endswith('.css') for path in paths)
    assert any(path.endswith('.js') for path in paths)
    for path in paths:
        asset = client.get(path)
        assert asset.status_code == 200
        min_bytes = 1000 if path.endswith(('.js', '.css')) else 100
        assert len(asset.content) > min_bytes
    assert client.get('/static/missing.js').status_code == 404
    assert client.get('/static/index.html').status_code == 403
    docs = client.get('/docs')
    assert docs.status_code == 200
    assert 'cdn.jsdelivr.net' not in docs.text
    assert client.get('/static/apidocs/swagger-ui-bundle.js').status_code == 200
    assert client.get('/static/apidocs/swagger-ui.css').status_code == 200
    assert client.get('/openapi.json').status_code == 200


def test_ui_public_shell_cannot_bypass_token(tmp_path):
    with TestClient(create_app(str(tmp_path / 'ui.db'), mode='production', public_origin='https://localhost:8000'), base_url='https://localhost:8000') as c:
        assert c.get('/').status_code == 200
        assert any('/static/assets/' in value for value in re.findall(r'(?:src|href)="([^"]+)"', c.get('/').text))
        assert c.get('/api/ledgers').status_code == 401
        assert 'test-only-' not in c.get('/').text


def test_ui_can_run_outside_source_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with TestClient(create_app(str(tmp_path / 'relocated.db'), mode='development', public_origin='http://localhost:8000'), base_url='http://localhost:8000') as c:
        assert c.get('/').status_code == 200
        assert any('/static/assets/' in value for value in re.findall(r'(?:src|href)="([^"]+)"', c.get('/').text))
        for path in re.findall(r'(?:src|href)="(/static/[^"]+)"', c.get('/').text):
            assert c.get(path).status_code == 200
