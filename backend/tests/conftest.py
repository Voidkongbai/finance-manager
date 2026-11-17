import pytest
from pathlib import Path
import secrets
from finance_manager import security
from fastapi.testclient import TestClient
from finance_manager.api import create_app


def pytest_configure(config):
    if config.option.basetemp is None:
        config.option.basetemp = str(Path(__file__).resolve().parents[2] / 'runtime' / 'test-tmp')


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(str(tmp_path / 'test.sqlite3'), mode='development', public_origin='http://localhost:8000'), base_url='http://localhost:8000') as c:
        c.database_path = str(tmp_path / 'test.sqlite3')
        password = secrets.token_urlsafe(24)
        c.test_password = password
        c.user_id = security.create_user(c.database_path, 'fixture-user', password)
        sign_in(c, 'fixture-user', password)
        yield c


def sign_in(client, username, password):
    client.headers['Origin'] = str(client.base_url).rstrip('/')
    pre = client.get('/api/auth/csrf')
    assert pre.status_code == 200
    response = client.post('/api/auth/login', json={'username': username, 'password': password}, headers={'X-CSRF-Token': pre.json()['csrf_token']})
    assert response.status_code == 200, response.status_code
    client.headers['X-CSRF-Token'] = response.json()['csrf_token']
    return response


def post(client, url, data):
    response = client.post(url, json=data)
    assert response.status_code in (200, 201), response.text
    return response.json()


@pytest.fixture
def book(client):
    ledger = post(client, '/api/ledgers', {'name': '测试账本'})
    root = f"/api/ledgers/{ledger['id']}"
    bank = post(client, root + '/accounts', {'external_key': 'bank', 'name': '银行', 'type': 'bank', 'opening_balance': '1000.00'})['item']
    cash = post(client, root + '/accounts', {'external_key': 'cash', 'name': '现金', 'type': 'cash'})['item']
    card = post(client, root + '/accounts', {'external_key': 'card', 'name': '信用卡', 'type': 'credit', 'opening_balance': '-200.00'})['item']
    income = post(client, root + '/categories', {'external_key': 'salary', 'name': '工资', 'kind': 'income'})['item']
    expense = post(client, root + '/categories', {'external_key': 'food', 'name': '餐饮', 'kind': 'expense'})['item']
    return {'ledger': ledger, 'root': root, 'bank': bank['id'], 'cash': cash['id'], 'card': card['id'], 'income': income['id'], 'expense': expense['id']}


def tx(client, book, key='e1', kind='expense', amount='10.00', **extra):
    data = {'external_key': key, 'kind': kind, 'amount': amount, 'date': '2026-01-10'}
    if kind == 'income':
        data.update(destination_account_id=book['bank'], category_id=book['income'])
    elif kind == 'expense':
        data.update(source_account_id=book['bank'], category_id=book['expense'])
    elif kind in ('transfer', 'repayment'):
        data.update(source_account_id=book['bank'], destination_account_id=book['card' if kind == 'repayment' else 'cash'])
    elif kind == 'refund':
        data.update(destination_account_id=book['cash'])
    data.update(extra)
    return client.post(book['root'] + '/transactions', json=data)
