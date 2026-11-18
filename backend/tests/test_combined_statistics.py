from fastapi.testclient import TestClient

from conftest import post, sign_in, tx
from finance_manager import security
from finance_manager.api import create_app


def add_book(client, name, currency):
    ledger = post(client, '/api/ledgers', {'name': name, 'currency': currency})
    root = '/api/ledgers/' + ledger['id']
    bank = post(client, root + '/accounts', {'name': '银行', 'external_key': 'bank'})['item']
    categories = {}
    for kind in ('income', 'expense'):
        categories[kind] = post(client, root + '/categories', {
            'name': '餐饮', 'kind': kind, 'external_key': kind,
        })['item']['id']
    return {'ledger': ledger, 'root': root, 'bank': bank['id'], **categories}


def test_combines_selected_ledgers_exactly_and_groups_currencies(client, book):
    second = add_book(client, '第二本人民币账本', 'CNY')
    usd = add_book(client, '美元账本', 'USD')

    assert tx(client, book, kind='income', amount='0.10').status_code == 200
    expense = tx(client, book, key='meal', amount='4.10').json()['item']
    assert tx(client, book, key='refund', kind='refund', amount='0.40',
              refund_of_id=expense['id'], date='2026-02-01').status_code == 200
    assert tx(client, book, key='transfer', kind='transfer', amount='10').status_code == 200
    assert tx(client, book, key='repay', kind='repayment', amount='99').status_code == 200
    assert tx(client, second, kind='income', amount='0.20').status_code == 200
    assert tx(client, second, key='meal', amount='5.20').status_code == 200
    voided = tx(client, second, key='mistake', amount='90').json()['item']
    post(client, second['root'] + '/transactions/' + voided['id'] + '/void', {'reason': '撤销'})
    assert tx(client, usd, kind='income', amount='8').status_code == 200

    first_id = book['ledger']['id']
    second_id = second['ledger']['id']
    filtered = client.get('/api/statistics', params=[
        ('ledger_id', first_id), ('ledger_id', second_id), ('ledger_id', first_id),
    ])
    assert filtered.status_code == 200
    assert filtered.headers['cache-control'] == 'no-store'
    data = filtered.json()
    assert data['ledger_count'] == 2
    cny, = data['groups']
    assert cny['currency'] == 'CNY'
    assert cny['ledger_count'] == 2
    assert cny['total'] == {
        'income': '0.30', 'gross_expense': '9.30', 'refunds': '0.40',
        'net_expense': '8.90', 'net_income': '-8.60',
    }
    assert [(row['month'], row['net_expense']) for row in cny['months']] == [
        ('2026-01', '9.30'), ('2026-02', '-0.40'),
    ]
    assert [(row['kind'], row['name'], row['net_expense']) for row in cny['categories']] == [
        ('expense', '餐饮', '8.90'), ('income', '工资', '0.00'), ('income', '餐饮', '0.00'),
    ]

    all_books = client.get('/api/statistics').json()
    assert all_books['ledger_count'] == 3
    assert [(row['currency'], row['total']['income']) for row in all_books['groups']] == [
        ('CNY', '0.30'), ('USD', '8.00'),
    ]
    feb = client.get('/api/statistics', params={
        'ledger_id': [first_id, second_id], 'start_date': '2026-02-01', 'end_date': '2026-02-01',
    }).json()['groups'][0]
    assert feb['total']['net_expense'] == '-0.40'
    assert feb['total']['income'] == '0.00'
    assert client.get('/api/statistics?start_date=2026-03-01&end_date=2026-02-01').status_code == 422


def test_combined_statistics_require_session_and_reject_unowned_selection(client, book):
    other_password = 'temporary-test-password-123'
    security.create_user(client.database_path, 'another-user', other_password)
    with TestClient(
        create_app(client.database_path, mode='development', public_origin='http://localhost:8000'),
        base_url='http://localhost:8000',
    ) as other:
        assert other.get('/api/statistics').status_code == 401
        sign_in(other, 'another-user', other_password)
        assert other.get('/api/statistics').json() == {'ledger_count': 0, 'groups': []}
        other_book = add_book(other, '他人的账本', 'EUR')
        assert other.get('/api/statistics').json()['groups'][0]['currency'] == 'EUR'
        missing_ids = [other_book['ledger']['id'], 'missing-book']
        for invalid in missing_ids:
            response = client.get('/api/statistics', params={'ledger_id': [book['ledger']['id'], invalid]})
            assert response.status_code == 404
            assert 'groups' not in response.json()

    mine = client.get('/api/statistics').json()
    assert mine['ledger_count'] == 1
    assert mine['groups'][0]['currency'] == 'CNY'
