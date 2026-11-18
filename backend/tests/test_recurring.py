from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3

from finance_manager import db
from conftest import post


def create_bill(client, book, **changes):
    payload = {
        'external_key': 'monthly-cloud',
        'name': '云盘订阅',
        'amount': '12.99',
        'first_due_date': '2024-01-31',
        'account_id': book['bank'],
        'category_id': book['expense'],
        **changes,
    }
    return post(client, book['root'] + '/recurring-bills', payload)['item']


def test_month_end_confirmation_concurrency_and_void(client, book):
    bill = create_bill(client, book)
    root = book['root'] + '/recurring-bills'
    assert client.get(root, params={'month': '2023-12'}).json()['items'][0]['status'] == 'not_started'
    assert client.get(root, params={'month': '2024-02'}).json()['items'][0]['due_date'] == '2024-02-29'
    assert client.get(root, params={'month': '2024-03'}).json()['items'][0]['due_date'] == '2024-03-31'
    assert client.get(root, params={'month': '2025-02'}).json()['items'][0]['due_date'] == '2025-02-28'
    assert client.get(book['root'] + '/statistics').json()['total']['net_expense'] == '0.00'
    address = root + '/' + bill['id'] + '/entries/2024-02'
    payload = {'paid_date': '2024-03-01', 'amount': '13.99'}

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _: post(client, address, payload), range(2)))
    assert sorted(reply['created'] for reply in replies) == [False, True]
    assert replies[0]['item']['id'] == replies[1]['item']['id']
    assert client.post(address, json={**payload, 'amount': '12.99'}).status_code == 409
    feb = client.get(root, params={'month': '2024-02'}).json()['items'][0]
    assert (feb['status'], feb['paid_date'], feb['paid_amount']) == ('paid', '2024-03-01', '13.99')
    totals = client.get(book['root'] + '/statistics').json()
    assert [(row['month'], row['net_expense']) for row in totals['months']] == [('2024-03', '13.99')]
    transaction = replies[0]['item']
    post(client, book['root'] + '/transactions/' + transaction['id'] + '/void', {'reason': '日期修正'})
    assert client.get(root, params={'month': '2024-02'}).json()['items'][0]['status'] == 'void'
    assert post(client, address, {'paid_date': '2024-02-29', 'amount': '13.99'})['created']
    assert client.get(book['root'] + '/transactions').json()['total'] == 1


def test_recurring_references_and_pause(client, book):
    bill = create_bill(client, book)
    root = book['root'] + '/recurring-bills/' + bill['id']
    params = {'name': bill['name'], 'amount': '20', 'account_id': book['bank'], 'category_id': book['expense']}
    assert client.put(root, json={**params, 'active': False}).json()['active'] is False
    address = root + '/entries/2024-02'
    assert client.post(address, json={'paid_date': '2024-02-29', 'amount': '20'}).status_code == 409
    assert client.put(root, json={**params, 'category_id': book['income'], 'active': True}).status_code == 422
    another = post(client, '/api/ledgers', {'name': '另一账本'})
    assert client.put('/api/ledgers/' + another['id'] + '/recurring-bills/' + bill['id'],
                      json={**params, 'active': True}).status_code == 422
    assert client.put(root, json={**params, 'active': True}).status_code == 200
    assert post(client, address, {'paid_date': '2024-02-29', 'amount': '20'})['item']['amount'] == '20.00'


def test_v2_migration_preserves_category_and_creates_backup(tmp_path):
    path = tmp_path / 'v2.sqlite3'
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript(db.SCHEMA_V1 + db.MIGRATION_2)
        connection.execute("INSERT INTO ledgers(id,name,currency,created_at) VALUES('book','旧账本','CNY','2024-01-01')")
        connection.execute("INSERT INTO categories VALUES('food','book','meal','餐饮','expense')")
        connection.commit()

    db.initialize(str(path))
    with db.reading(str(path)) as connection:
        assert tuple(connection.execute('SELECT id,icon FROM categories').fetchone()) == ('food', 'tag')
        assert list(connection.execute('SELECT * FROM recurring_bills')) == []
        assert connection.execute('PRAGMA user_version').fetchone()[0] == 3
    backup, = tmp_path.glob('pre-migrate-*.sqlite3')
    with closing(sqlite3.connect(backup)) as connection:
        assert connection.execute('PRAGMA user_version').fetchone()[0] == 2
        assert connection.execute('SELECT name FROM categories').fetchone()[0] == '餐饮'
