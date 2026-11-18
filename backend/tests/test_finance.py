from concurrent.futures import ThreadPoolExecutor
import sqlite3

import pytest
from fastapi.testclient import TestClient

from finance_manager import db
from finance_manager.api import create_app
from finance_manager.models import TransactionIn, money
from conftest import post, tx


def test_opening_balance_and_exact_calculation(client, book):
    root = book['root']
    assert client.get(root + '/statistics').json()['total']['income'] == '0.00'
    assert client.get(root + '/balances').json()['net_balance'] == '800.00'
    assert tx(client, book, amount='0.10').status_code == 200
    assert tx(client, book, key='e2', amount='0.20').status_code == 200
    balances = client.get(root + '/balances').json()
    assert balances['net_balance'] == '799.70'
    assert client.get(root + '/statistics').json()['total']['net_expense'] == '0.30'
    assert tx(client, book, key='large', kind='income', amount='999999999999.99').status_code == 200
    assert client.get(root + '/balances').json()['net_balance'] == '1000000000799.69'


@pytest.mark.parametrize('value', ['0', '-0.01', '1.001', 'NaN', 'Infinity', '1e2', '01.00', '1000000000000.00', ' 1', 1.2, 1, None, True])
def test_invalid_amount_rejected(client, book, value):
    response = tx(client, book, amount=value)
    assert response.status_code == 422
    assert client.get(book['root'] + '/transactions').json()['total'] == 0


@pytest.mark.parametrize('value', ['2026-02-30', '2026-1-01', '2026-01-01T00:00:00Z', 'bad'])
def test_invalid_date(client, book, value):
    assert tx(client, book, date=value).status_code == 422


def test_transfer_repayment_conservation_and_statistics(client, book):
    assert tx(client, book, key='t', kind='transfer', amount='100.00').status_code == 200
    assert tx(client, book, key='r', kind='repayment', amount='200.00').status_code == 200
    result = client.get(book['root'] + '/balances').json()
    assert result['net_balance'] == '800.00'
    amounts = {r['external_key']: r['balance'] for r in result['items']}
    assert amounts == {'bank': '700.00', 'cash': '100.00', 'card': '0.00'}
    assert all(v == '0.00' for v in client.get(book['root'] + '/statistics').json()['total'].values())
    assert tx(client, book, key='same', kind='transfer', destination_account_id=book['bank']).status_code == 422
    assert tx(client, book, key='wrong', kind='repayment', destination_account_id=book['cash']).status_code == 422
    assert tx(client, book, key='bad', kind='transfer', destination_account_id='missing').status_code == 422
    assert client.get(book['root'] + '/transactions').json()['total'] == 2


def test_book_isolation_and_category_type(client, book):
    other = post(client, '/api/ledgers', {'name': '另一账本'})
    other_root = f"/api/ledgers/{other['id']}"
    other_account = post(client, other_root + '/accounts', {'external_key': 'bank', 'name': '另一账户'})['item']['id']
    other_category = post(client, other_root + '/categories', {'external_key': 'food', 'name': '另一分类', 'kind': 'expense'})['item']['id']
    assert tx(client, book, key='shared-account', source_account_id=other_account).status_code == 200
    assert tx(client, book, category_id=other_category).status_code == 422
    assert tx(client, book, category_id=book['income']).status_code == 422
    original = tx(client, book).json()['item']
    assert client.get(other_root + '/transactions/' + original['id']).status_code == 422
    assert client.post(other_root + '/transactions/' + original['id'] + '/void', json={'reason': '更正'}).status_code == 422
    assert client.get(other_root + '/statistics').json()['total']['net_expense'] == '0.00'
    with db.transaction(client.database_path) as c:
        with pytest.raises(sqlite3.IntegrityError):
            c.execute('UPDATE transactions SET source_account_id=? WHERE id=?', (other_account, original['id']))


def test_category_icons_round_trip_and_statistics(client, book):
    root = book['root']
    coffee = post(client, root + '/categories', {
        'external_key': 'coffee', 'name': '咖啡', 'kind': 'expense', 'icon': 'coffee',
    })['item']
    assert coffee['icon'] == 'coffee'
    saved = {item['id']: item['icon'] for item in client.get(root + '/categories').json()}
    assert saved[coffee['id']] == 'coffee'
    assert tx(client, book, category_id=coffee['id']).status_code == 200
    assert client.get(root + '/transactions').json()['items'][0]['category_id'] == coffee['id']
    assert client.get(root + '/statistics').json()['categories'][0]['icon'] == 'coffee'

    salary_url = root + f"/categories/{book['income']}/icon"
    legacy = client.patch(salary_url, json={'icon': 'salary'})
    assert legacy.status_code == 200 and legacy.json()['icon'] == 'salary'
    bonus = client.patch(salary_url, json={'icon': 'bonus'})
    assert bonus.status_code == 200 and bonus.json()['icon'] == 'bonus'
    assert client.patch(salary_url, json={'icon': 'invalid-icon'}).status_code == 422
    saved = {item['id']: item['icon'] for item in client.get(root + '/categories').json()}
    assert saved == {coffee['id']: 'coffee', book['income']: 'bonus', book['expense']: 'tag'}
    assert tx(client, book, key='bonus', kind='income').status_code == 200
    stats = client.get(root + '/statistics').json()['categories']
    assert {row['name']: row['icon'] for row in stats} == {'咖啡': 'coffee', '工资': 'bonus'}


def test_refund_limits_dates_void_and_idempotency(client, book):
    expense = tx(client, book, amount='100.00').json()['item']
    ref = expense['id']
    assert tx(client, book, key='bad-date', kind='refund', refund_of_id=ref, date='2026-01-09').status_code == 422
    assert tx(client, book, key='bad-cat', kind='refund', refund_of_id=ref, category_id=book['income']).status_code == 422
    assert tx(client, book, key='over', kind='refund', amount='100.01', refund_of_id=ref).status_code == 409
    refund = tx(client, book, key='ref1', kind='refund', amount='60.00', refund_of_id=ref, date='2026-02-01').json()['item']
    assert tx(client, book, key='ref2', kind='refund', amount='40.01', refund_of_id=ref).status_code == 409
    repeated = tx(client, book, key='ref1', kind='refund', amount='60', refund_of_id=ref, date='2026-02-01').json()
    assert repeated['created'] is False
    assert repeated['item']['id'] == refund['id']
    assert tx(client, book, key='ref1', kind='refund', amount='59', refund_of_id=ref, date='2026-02-01').status_code == 409
    root = book['root']
    assert client.post(root + f'/transactions/{ref}/void', json={'reason': '更正'}).status_code == 409
    assert client.post(root + f"/transactions/{refund['id']}/void", json={'reason': '取消退款'}).status_code == 200
    assert client.post(root + f'/transactions/{ref}/void', json={'reason': '更正'}).status_code == 200
    assert client.post(root + f'/transactions/{ref}/void', json={'reason': '另一原因'}).status_code == 409
    assert tx(client, book, key='new-ref', kind='refund', refund_of_id=ref).status_code == 422
    # 重试不复活已作废交易。
    assert tx(client, book, amount='100').json()['item']['status'] == 'void'
    assert tx(client, book, key='ref1', kind='refund', amount='60', refund_of_id=ref, date='2026-02-01').json()['created'] is False
    assert client.get(root + '/statistics').json()['total']['net_expense'] == '0.00'
    assert client.get(root + '/balances').json()['net_balance'] == '800.00'
    actions = [a['action'] for a in client.get(root + '/audit').json()['items']]
    assert actions.count('transaction.void') == 2


def test_refund_not_income_or_transfer(client, book):
    income = tx(client, book, key='inc', kind='income').json()['item']['id']
    assert tx(client, book, key='ref', kind='refund', refund_of_id=income).status_code == 422
    other = post(client, '/api/ledgers', {'name': '其他'})
    data = {'external_key': 'r', 'kind': 'refund', 'date': '2026-01-10', 'amount': '1', 'destination_account_id': book['bank'], 'refund_of_id': income}
    assert client.post(f"/api/ledgers/{other['id']}/transactions", json=data).status_code == 422


def test_statistics_inclusive_dates_refund_month_and_filters(client, book):
    exp = tx(client, book, amount='100.00', date='2026-01-31').json()['item']
    tx(client, book, key='inc', kind='income', amount='300.00', date='2026-01-01')
    tx(client, book, key='refund', kind='refund', amount='40.00', date='2026-02-01', refund_of_id=exp['id'])
    tx(client, book, key='transfer', kind='transfer', amount='5.00')
    root = book['root']
    stats = client.get(root + '/statistics').json()
    assert stats['total'] == {'income': '300.00', 'gross_expense': '100.00', 'refunds': '40.00', 'net_expense': '60.00', 'net_income': '240.00'}
    assert stats['months'][1]['month'] == '2026-02'
    assert stats['months'][1]['net_expense'] == '-40.00'
    feb = client.get(root + '/statistics?start_date=2026-02-01&end_date=2026-02-01').json()
    assert feb['total']['refunds'] == '40.00'
    assert feb['total']['income'] == '0.00'
    assert feb['categories'][0]['name'] == '餐饮'
    assert client.get(root + '/balances?as_of=2026-01-31').json()['net_balance'] == '1000.00'
    assert client.get(root + '/balances').json()['net_balance'] == '1040.00'
    assert client.get(root + '/transactions?limit=1&offset=1').json()['total'] == 4
    assert len(client.get(root + '/transactions?limit=1&offset=1').json()['items']) == 1
    default_order = client.get(root + '/transactions').json()['items']
    newest_page = client.get(root + '/transactions?sort=newest&limit=2&offset=1').json()['items']
    assert [row['id'] for row in newest_page] == [row['id'] for row in default_order[::-1][1:3]]
    assert client.get(root + '/transactions?kind=refund').json()['total'] == 1
    assert client.get(root + f"/transactions?account_id={book['cash']}").json()['total'] == 2
    assert client.get(root + '/transactions?limit=201').status_code == 422
    assert client.get(root + '/statistics?start_date=2026-02-01&end_date=2026-01-01').status_code == 422


def test_entity_and_transaction_idempotency(client, book):
    account = {'external_key': 'bank', 'name': '银行', 'type': 'bank', 'opening_balance': '1000'}
    assert post(client, book['root'] + '/accounts', account)['created'] is False
    account['opening_balance'] = '0'
    assert client.post(book['root'] + '/accounts', json=account).status_code == 409
    first = tx(client, book).json()
    second = tx(client, book, amount='10').json()
    assert first['item']['id'] == second['item']['id']
    assert second['created'] is False
    assert tx(client, book, amount='11').status_code == 409
    assert client.patch(book['root'] + '/transactions/' + first['item']['id'], json={'amount': '1'}).status_code == 405


def test_auth_startup_and_no_input_leak(tmp_path):
    import secrets
    from finance_manager import security
    from conftest import sign_in
    with TestClient(create_app(str(tmp_path / 'auth.db'), mode='production', public_origin='https://localhost:8000'), base_url='https://localhost:8000') as c:
        assert c.get('/health').status_code == 200
        assert c.get('/api/ledgers').status_code == 401
        assert c.get('/api/ledgers', headers={'Authorization':'Bearer legacy-shared-key'}).status_code == 401
        password = secrets.token_urlsafe(24)
        security.create_user(str(tmp_path / 'auth.db'), 'auth-user', password)
        sign_in(c, 'auth-user', password)
        assert c.get('/api/ledgers').status_code == 200
        response = c.post('/api/ledgers', json={'name':'private-content','unknown':'secret-value'})
        assert response.status_code == 422
        assert 'secret-value' not in response.text
    for origin in ('', 'http://localhost:8000'):
        with pytest.raises(ValueError):
            create_app(str(tmp_path / 'invalid.db'), mode='production', public_origin=origin)


def test_concurrent_refunds_serialized(client, book):
    ref = tx(client, book, amount='100.00').json()['item']['id']
    def submit(key):
        return tx(client, book, key=key, kind='refund', amount='60.00', refund_of_id=ref).status_code
    with ThreadPoolExecutor(max_workers=2) as executor:
        statuses = list(executor.map(submit, ['r-a', 'r-b']))
    assert sorted(statuses) == [200, 409]
    assert client.get(book['root'] + '/statistics').json()['total']['refunds'] == '60.00'


@pytest.mark.parametrize('field', ['source_account_id', 'destination_account_id', 'category_id', 'refund_of_id'])
def test_empty_reference_rejected(client, book, field):
    assert tx(client, book, **{field: ''}).status_code == 422


def test_full_refund_and_void_refund_reopens_limit(client, book):
    original = tx(client, book, amount='100.00').json()['item']['id']
    refund1 = tx(client, book, key='r1', kind='refund', amount='60.00', refund_of_id=original).json()['item']['id']
    assert tx(client, book, key='r2', kind='refund', amount='40.00', refund_of_id=original).status_code == 200
    assert client.get(book['root'] + '/statistics').json()['total']['net_expense'] == '0.00'
    assert tx(client, book, key='r3', kind='refund', amount='0.01', refund_of_id=original).status_code == 409
    assert client.post(book['root'] + f'/transactions/{refund1}/void', json={'reason': '退款撤销'}).status_code == 200
    assert tx(client, book, key='r4', kind='refund', amount='60.00', refund_of_id=original).status_code == 200
    assert client.get(book['root'] + '/statistics').json()['total']['net_expense'] == '0.00'


@pytest.mark.parametrize('name', ['bad\x00name', 'bad\uffffname', 'bad\ud800name', 'bad\x7fname'])
def test_unsafe_xml_text_rejected(client, name):
    import json
    response = client.post('/api/ledgers', content=json.dumps({'name': name}), headers={'Content-Type': 'application/json'})
    assert response.status_code == 422


def test_regular_request_body_limit(client):
    assert client.post('/api/ledgers', content=b'x' * (256 * 1024 + 1)).status_code == 413
