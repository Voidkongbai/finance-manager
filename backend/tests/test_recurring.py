from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3
import secrets

import pytest
from fastapi.testclient import TestClient

from finance_manager import db, security, service
from finance_manager.api import create_app
from finance_manager.models import money
from conftest import post, sign_in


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
        assert connection.execute('PRAGMA user_version').fetchone()[0] == db.SCHEMA_VERSION
    backup, = tmp_path.glob('pre-migrate-*.sqlite3')
    with closing(sqlite3.connect(backup)) as connection:
        assert connection.execute('PRAGMA user_version').fetchone()[0] == 2
        assert connection.execute('SELECT name FROM categories').fetchone()[0] == '餐饮'


@pytest.mark.parametrize('unit,count,anchor,month,expected', [
    ('day', 1, '0001-01-01', '9999-12', list(range(1, 32))),
    ('day', 2, '2023-12-29', '2024-01', list(range(2, 32, 2))),
    ('week', 1, '2023-12-30', '2024-01', [6, 13, 20, 27]),
    ('week', 2, '2023-12-30', '2024-01', [13, 27]),
    ('month', 2, '2023-12-31', '2024-02', [29]),
    ('month', 2, '2023-12-31', '2024-03', []),
    ('month', 2, '2023-12-31', '2024-08', [31]),
    ('year', 1, '2020-02-29', '2021-02', [28]),
    ('year', 1, '2020-02-29', '2024-02', [29]),
    ('year', 2, '2020-02-29', '2023-02', []),
    ('year', 2, '2020-02-29', '2024-02', [29]),
])
def test_single_month_schedule(client, book, unit, count, anchor, month, expected):
    bill = create_bill(client, book, interval_unit=unit, interval_count=count, first_due_date=anchor)
    root = book['root'] + '/recurring-bills'
    items = client.get(root, params={'month': month}).json()['items']
    assert {item['id'] for item in items} == {bill['id']}
    expected_dates = [f'{month}-{day:02d}' for day in expected] or [None]
    assert [item['due_date'] for item in items] == expected_dates
    assert {item['status'] for item in items} == ({'pending'} if expected else {'not_due'})
    assert all(not item['frequency_locked'] for item in items)


def test_same_month_entries_book_individually_and_lock_frequency(client, book):
    bill = create_bill(client, book)
    root = book['root'] + '/recurring-bills'
    address = root + '/' + bill['id']
    settings = {key: bill[key] for key in ('name', 'amount', 'account_id', 'category_id', 'active')}
    assert client.put(address, json={**settings, 'interval_unit': 'week', 'interval_count': 2}).status_code == 200
    month = '2024-02'
    entries = address + '/entries/'
    first, second = f'{month}-14', f'{month}-28'
    payload = {'paid_date': '2024-02-15', 'amount': '13'}
    assert client.post(entries + month, json=payload).status_code == 422
    assert client.post(entries + '2024-02-15', json=payload).status_code == 422
    assert client.post(entries + '2024-02-30', json=payload).status_code == 422
    assert client.get(book['root'] + '/transactions').json()['total'] == 0
    other = post(client, '/api/ledgers', {'name': '隔离测试'})
    other_root = '/api/ledgers/' + other['id'] + '/recurring-bills'
    assert client.get(other_root, params={'month': month}).json()['items'] == []
    assert client.post(f"{other_root}/{bill['id']}/entries/{first}", json=payload).status_code == 422

    payments = {first: payload, second: {'paid_date': '2024-03-01', 'amount': '15.01'}}
    with ThreadPoolExecutor(max_workers=3) as pool:
        replies = list(pool.map(lambda due: post(client, entries + due, payments[due]), [first, first, second]))
    assert sorted(reply['created'] for reply in replies[:2]) == [False, True]
    assert replies[0]['item']['id'] == replies[1]['item']['id'] != replies[2]['item']['id']
    items = client.get(root, params={'month': month}).json()['items']
    assert [(item['due_date'], item['paid_date'], item['paid_amount'], item['status']) for item in items] == [
        (first, '2024-02-15', '13.00', 'paid'),
        (second, '2024-03-01', '15.01', 'paid'),
    ]
    assert all(item['frequency_locked'] for item in items)
    totals = client.get(book['root'] + '/statistics').json()
    assert [(row['month'], row['net_expense']) for row in totals['months']] == [
        ('2024-02', '13.00'), ('2024-03', '15.01'),
    ]
    void_url = book['root'] + '/transactions/' + replies[0]['item']['id'] + '/void'
    post(client, void_url, {'reason': '合成扣款更正'})
    post(client, book['root'] + '/transactions/' + replies[2]['item']['id'] + '/void',
         {'reason': '合成扣款更正'})
    assert client.put(address, json={**settings, 'interval_count': 1}).status_code == 409
    paused = client.put(address, json={**settings, 'active': False}).json()
    assert (paused['interval_unit'], paused['interval_count'], paused['active']) == ('week', 2, False)
    assert client.post(entries + first, json=payload).status_code == 409
    assert client.put(address, json=settings).status_code == 200
    assert post(client, entries + first, {**payload, 'amount': '14.00'})['created']
    assert client.get(book['root'] + '/transactions', params={'status': 'all'}).json()['total'] == 3


@pytest.mark.parametrize('changes', [
    {'interval_unit': 'hour'}, {'interval_count': 0}, {'interval_count': 1000}, {'interval_count': '2'},
])
def test_interval_validation(client, book, changes):
    response = client.post(book['root'] + '/recurring-bills', json={
        'external_key': 'invalid', 'name': '合成计划', 'amount': '1', 'first_due_date': '2024-01-01',
        'account_id': book['bank'], 'category_id': book['expense'], **changes,
    })
    assert response.status_code == 422


def test_v3_migration_preserves_paid_and_void_entries_audit_and_wal(tmp_path):
    path = str(tmp_path / 'v3.sqlite3')
    with closing(db.connect(path)) as old:
        old.executescript(db.SCHEMA_V1 + db.MIGRATION_2 + db.MIGRATION_3)
        old.execute('PRAGMA journal_mode=WAL')
        old.execute('PRAGMA wal_autocheckpoint=0')
        password = secrets.token_urlsafe(24)
        owner = security.create_user(path, 'migration-user', password)
        with old as connection:
            connection.execute('BEGIN IMMEDIATE')
            connection.execute(
                "INSERT INTO ledgers VALUES('book','旧账本','CNY','2024-01-01',?)", (owner,),
            )
            connection.execute("INSERT INTO accounts VALUES('bank','book','bank','旧账户','bank',50000)")
            connection.execute("INSERT INTO categories VALUES('power','book','power','电费','expense','utilities')")
            connection.execute(
                "INSERT INTO recurring_bills VALUES('bill','book','power','旧电费','2024-01-31',1000,'bank','power',1)"
            )
            for key, due, paid, amount, voided in (
                ('original', '2024-02-29', '2024-02-29', '9', True),
                ('corrected', '2024-02-29', '2024-03-01', '10.01', False),
                ('voided', '2024-03-31', '2024-03-31', '11', True),
            ):
                connection.execute("""
                    INSERT INTO transactions(id,ledger_id,external_key,kind,date,amount_cents,
                        source_account_id,category_id,memo,fingerprint,created_at)
                    VALUES(?,'book',?,'expense',?,?,'bank','power','旧月付','v3-fixture','2024-01-01')
                """, (key, key, paid, money(amount)))
                connection.execute(
                    """INSERT INTO recurring_entries VALUES('book','bill',?,?,?)
                       ON CONFLICT(bill_id,month) DO UPDATE SET transaction_id=excluded.transaction_id""",
                    (due[:7], due, key),
                )
                service.audit(connection, 'book', 'bill', 'recurring.confirm', {
                    'month': due[:7], 'due_date': due, 'transaction_id': key,
                })
                if voided:
                    service.void_transaction(connection, 'book', key, '旧流水作废')
        snapshots = {
            table: [tuple(row) for row in old.execute(f'SELECT * FROM {table} ORDER BY id')]
            for table in ('ledgers', 'accounts', 'categories', 'transactions', 'audit_events')
        }
        entry_query = 'SELECT ledger_id,bill_id,due_date,transaction_id FROM recurring_entries ORDER BY due_date'
        entries = [tuple(row) for row in old.execute(entry_query)]
        assert (tmp_path / 'v3.sqlite3-wal').stat().st_size > 0

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(db.initialize, [path, path]))

    backup, = tmp_path.glob('pre-migrate-*.sqlite3')
    for database, version in ((backup, 3), (path, db.SCHEMA_VERSION)):
        with db.reading(str(database)) as connection:
            assert connection.execute('PRAGMA user_version').fetchone()[0] == version
            assert connection.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
            assert list(connection.execute('PRAGMA foreign_key_check')) == []
            assert [tuple(row) for row in connection.execute(entry_query)] == entries
            assert tuple(connection.execute(
                'SELECT first_due_date,amount_cents,active FROM recurring_bills'
            ).fetchone()) == ('2024-01-31', 1000, 1)
            for table, expected in snapshots.items():
                assert [tuple(row) for row in connection.execute(f'SELECT * FROM {table} ORDER BY id')] == expected

    origin = 'http://localhost:8000'
    with TestClient(create_app(path, public_origin=origin, mode='development'), base_url=origin) as client:
        sign_in(client, 'migration-user', password)
        root = '/api/ledgers/book/recurring-bills'
        february = client.get(root, params={'month': '2024-02'}).json()['items'][0]
        march = client.get(root, params={'month': '2024-03'}).json()['items'][0]
        assert (february['interval_unit'], february['interval_count'], february['frequency_locked']) == ('month', 1, True)
        assert (february['due_date'], february['status'], february['transaction_id']) == ('2024-02-29', 'paid', entries[0][3])
        assert (march['due_date'], march['status'], march['transaction_id']) == ('2024-03-31', 'void', entries[1][3])
        replay = post(client, root + '/bill/entries/2024-02', {'paid_date': '2024-03-01', 'amount': '10.01'})
        assert not replay['created']
        assert replay['item']['id'] == entries[0][3]
