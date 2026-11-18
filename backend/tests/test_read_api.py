"""用真实回环 HTTP、管理命令和合成账本验证只读接口。"""
from collections import defaultdict
from contextlib import closing, contextmanager
from decimal import Decimal
import json
from pathlib import Path
import secrets
import socket
import sqlite3
import stat
import subprocess
import sys
from threading import Event, Thread

import httpx
import pytest
import uvicorn

from conftest import post, sign_in, tx
from finance_manager import db, security
from finance_manager.api import create_app

V1 = '/api/v1'
SUMMARY = V1 + '/spending/summary'
ENTRIES = V1 + '/spending/entries'
DATES = {'start_date': '2026-01-01', 'end_date': '2026-02-28'}
METRICS = ('gross_expense', 'refunds', 'net_expense')


@contextmanager
def serve(path):
    ready = Event()

    class Server(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets)
            ready.set()

    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        base = f'http://127.0.0.1:{port}'
        app = create_app(str(path), mode='development', public_origin=base)
        server = Server(uvicorn.Config(app, port=port, log_level='critical', access_log=False, proxy_headers=False))
        thread = Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
        thread.start()
        try:
            assert ready.wait(timeout=10) and server.started
            yield base
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive()


def admin(path, *args, expected=0):
    result = subprocess.run(
        [sys.executable, '-m', 'finance_manager.admin', '--database', str(path), *map(str, args)],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == expected, result.stderr
    return result.stdout


def issue(path, temp, ids, expected=0):
    output = temp / ('token-' + secrets.token_hex(8))
    command = ['read-token-issue', 'analyst-owner', '--output', output]
    for ledger_id in ids:
        command.extend(('--ledger-id', ledger_id))
    result = admin(path, *command, expected=expected)
    if expected:
        assert not output.exists()
        return
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    token = output.read_text().strip()
    assert token not in result
    output.unlink()
    return {'Authorization': 'Bearer ' + token}, json.loads(result)['id']


def make_book(client, name, currency):
    ledger = post(client, '/api/ledgers', {'name': name, 'currency': currency})
    root = '/api/ledgers/' + ledger['id']
    items = {'ledger': ledger, 'root': root}
    for account in ('bank', 'cash', 'card'):
        items[account] = post(client, root + '/accounts', {
            'name': account, 'external_key': account, 'type': 'credit' if account == 'card' else 'bank',
            'opening_balance': '100.00',
        })['item']['id']
    for key, name, kind in (('expense', '餐饮', 'expense'), ('other', '交通', 'expense'), ('income', '工资', 'income')):
        items[key] = post(client, root + '/categories', {
            'name': name, 'external_key': key, 'kind': kind,
        })['item']['id']
    return items


def get_json(client, route, params=None):
    response = client.get(route, params=params)
    assert response.status_code == 200, response.text
    assert response.headers['cache-control'] == 'no-store'
    return response.json()


def add_entry(client, book, key, amount, day, **fields):
    reply = tx(client, book, key=key, amount=amount, date=day, memo='仅网页可查的合成备注', **fields)
    assert reply.status_code == 200
    return reply.json()['item']['id']


def sum_entries(entries):
    gross = sum((Decimal(row['amount']) for row in entries if row['kind'] == 'expense'), Decimal('0.00'))
    refunds = sum((Decimal(row['amount']) for row in entries if row['kind'] == 'refund'), Decimal('0.00'))
    return dict(zip(METRICS, (str(gross), str(refunds), str(gross - refunds))))


def test_real_http_scope_and_pages_reconcile_web_statistics(tmp_path):
    path = tmp_path / 'http.db'
    db.initialize(path)
    password = secrets.token_urlsafe(24)
    security.create_user(path, 'analyst-owner', password)
    security.create_user(path, 'other-owner', password)
    with (
        serve(path) as base,
        httpx.Client(base_url=base, trust_env=False) as web,
        httpx.Client(base_url=base, trust_env=False) as other,
    ):
        sign_in(web, 'analyst-owner', password)
        sign_in(other, 'other-owner', password)
        a, b, usd, empty, private = [
            make_book(web, name, currency) for name, currency in
            [('CNY 甲', 'CNY'), ('CNY 乙', 'CNY'), ('美元', 'USD'), ('空账本', 'EUR'), ('未授权', 'CNY')]
        ]
        foreign = make_book(other, '别人的账本', 'CNY')['ledger']['id']
        ids = [book['ledger']['id'] for book in (a, b, usd, empty)]
        a_id, b_id, usd_id, empty_id = ids
        private_id = private['ledger']['id']
        add_entry(web, private, 'private-expense', '900', '2026-01-31')
        original = add_entry(web, a, 'jan-meal', '20.10', '2026-01-31')
        refund = add_entry(web, a, 'feb-refund', '5.25', '2026-02-01', kind='refund', refund_of_id=original)
        same_day = add_entry(web, a, 'jan-trip', '1.00', '2026-01-31', category_id=a['other'])
        b_expense = add_entry(web, b, 'jan-meal', '2.23', '2026-01-31')
        usd_expense = add_entry(web, usd, 'feb-meal', '3.01', '2026-02-28')
        for kind in ('income', 'transfer', 'repayment'):
            add_entry(web, a, kind, '90', '2026-02-01', kind=kind)
        voided = add_entry(web, a, 'voided', '50', '2026-02-01')
        post(web, a['root'] + f'/transactions/{voided}/void', {'reason': '合成测试'})
        voided_refund = add_entry(web, a, 'voided-refund', '2.11', '2026-02-01', kind='refund', refund_of_id=original)
        post(web, a['root'] + f'/transactions/{voided_refund}/void', {'reason': '合成测试'})
        add_entry(web, a, 'before', '12', '2025-12-31')
        add_entry(web, a, 'after', '12', '2026-03-01')

        issue(path, tmp_path, [a_id, foreign], expected=1)
        headers, _ = issue(path, tmp_path, ids + [a_id])
        new_book = make_book(web, '签发后新增', 'CNY')['ledger']['id']
        with httpx.Client(base_url=base, headers=headers, trust_env=False) as reader:
            books = get_json(reader, V1 + '/ledgers')['ledgers']
            assert [row['id'] for row in books] == sorted(ids)
            assert all(set(row) == {'id', 'name', 'currency'} for row in books)
            summary = get_json(reader, SUMMARY, DATES)
            assert summary['ledgers'] == books
            assert summary['filters'] == {**DATES, 'category_name': None}
            groups = {row['currency']: row for row in summary['groups']}
            assert groups['CNY']['total'] == dict(zip(METRICS, ('23.33', '5.25', '18.08')))
            assert groups['USD']['total'] == dict(zip(METRICS, ('3.01', '0.00', '3.01')))
            assert groups['EUR'] == {
                'currency': 'EUR', 'ledger_ids': [empty_id],
                'total': dict.fromkeys(METRICS, '0.00'), 'months': [], 'categories': [],
            }

            entries = []
            offset = 0
            while offset is not None:
                page = get_json(reader, ENTRIES, {**DATES, 'limit': 2, 'offset': offset})
                assert page['total'] == 5 and page['offset'] == offset and page['ledgers'] == books
                assert page['filters'] == summary['filters']
                entries.extend(page['items'])
                offset = page['next_offset']
            expected_ids = [usd_expense, refund, *[
                entry_id for _, entry_id in sorted([(a_id, original), (a_id, same_day), (b_id, b_expense)])
            ]]
            assert [row['id'] for row in entries] == expected_ids
            assert set(entries[0]) == {
                'id', 'ledger_id', 'kind', 'date', 'category_id', 'category_name', 'amount', 'currency', 'refund_of_id',
            }
            assert entries[1]['refund_of_id'] == original
            assert entries[1]['category_id'] == a['expense']
            assert entries[0]['refund_of_id'] is None
            assert get_json(reader, ENTRIES, {**DATES, 'offset': 200})['items'] == []

            for currency, group in groups.items():
                matching = [row for row in entries if row['currency'] == currency]
                assert group['total'] == sum_entries(matching)
                for dimension, name, key in (('months', 'month', 'date'), ('categories', 'name', 'category_name')):
                    by_key = defaultdict(list)
                    for row in matching:
                        by_key[row[key][:7] if key == 'date' else row[key]].append(row)
                    assert group[dimension] == [{name: item, **sum_entries(by_key[item])} for item in sorted(by_key)]

            jan = get_json(reader, SUMMARY, {**DATES, 'end_date': '2026-01-31', 'ledger_id': [a_id, a_id]})
            feb = get_json(reader, SUMMARY, {**DATES, 'start_date': '2026-02-01', 'ledger_id': a_id})
            assert [row['id'] for row in jan['ledgers']] == [a_id]
            assert jan['groups'][0]['total']['net_expense'] == '21.10'
            assert feb['groups'][0]['total']['net_expense'] == '-5.25'
            selected = {**DATES, 'ledger_id': [a_id, b_id], 'category_name': '餐饮'}
            filtered = get_json(reader, SUMMARY, selected)
            detail = get_json(reader, ENTRIES, selected)
            assert filtered['groups'][0]['total'] == sum_entries(detail['items'])
            assert {row['id'] for row in detail['items']} == {original, refund, b_expense}
            missing = get_json(reader, ENTRIES, {**DATES, 'category_name': '不存在'})
            assert missing['total'] == 0 and missing['next_offset'] is None

            web_summary = get_json(web, '/api/statistics', {**DATES, 'ledger_id': ids})
            for group in web_summary['groups']:
                assert {key: group['total'][key] for key in METRICS} == groups[group['currency']]['total']
            for route in (SUMMARY, ENTRIES):
                for forbidden in (private_id, foreign, new_book, 'missing'):
                    assert reader.get(route, params={**DATES, 'ledger_id': [a_id, forbidden]}).status_code == 404
                for bad in ({'start_date': '2026-02-30'}, {'start_date': '2026-03-01'},
                            {'end_date': '2026-02-28T00:00:00'}, {'ledger_id': ''}, {'unexpected': 'x'}):
                    assert reader.get(route, params={**DATES, **bad}).status_code == 422
                assert reader.get(route).status_code == 422
            assert reader.get(ENTRIES, params={**DATES, 'limit': 201}).status_code == 422
            assert reader.get(ENTRIES, params={**DATES, 'offset': 2**63}).status_code == 422

            assert reader.post(ENTRIES).status_code == 405
            for route in ('/api/auth/csrf', '/api/auth/session', '/api/ledgers', a['root'] + '/excel/export'):
                assert reader.get(route).status_code == 401
            assert web.post('/api/ledgers', json={'name': '禁止写入'}, headers=headers).status_code == 401
            assert web.get(V1 + '/ledgers').status_code == 401
            assert reader.get(V1 + '/ledgers', headers={'Origin': 'https://invalid.example'}).status_code == 403

            empty_headers, _ = issue(path, tmp_path, [empty_id])
            with db.transaction(path) as c:
                c.execute("UPDATE ledgers SET owner_user_id=NULL WHERE id=?", (empty_id,))
            assert empty_id not in [book['id'] for book in get_json(reader, V1 + '/ledgers')['ledgers']]
            assert reader.get(SUMMARY, params={**DATES, 'ledger_id': empty_id}).status_code == 404
            assert get_json(reader, SUMMARY, {**DATES, 'ledger_id': a_id})['ledgers'][0]['id'] == a_id
            with httpx.Client(base_url=base, headers=empty_headers, trust_env=False) as no_books:
                assert get_json(no_books, V1 + '/ledgers') == {'ledgers': []}
                assert get_json(no_books, SUMMARY, DATES)['groups'] == []
                assert get_json(no_books, ENTRIES, DATES)['items'] == []

        assert web.get(a['root'] + '/statistics').status_code == 200
        assert web.get('/').status_code == 200


def test_real_http_token_lifecycle_and_restore(tmp_path, monkeypatch):
    path = tmp_path / 'lifecycle.db'
    db.initialize(path)
    password = secrets.token_urlsafe(24)
    security.create_user(path, 'analyst-owner', password)
    with serve(path) as base, httpx.Client(base_url=base, trust_env=False) as client:
        sign_in(client, 'analyst-owner', password)
        book = make_book(client, '生命周期合成账本', 'CNY')
        ledger_id = book['ledger']['id']
        path_v1 = V1 + '/ledgers'
        response = client.get(path_v1)
        assert response.status_code == 401 and response.headers['www-authenticate'] == 'Bearer'

        headers, token_id = issue(path, tmp_path, [ledger_id])
        metadata, = json.loads(admin(path, 'read-token-list', 'analyst-owner'))
        assert metadata['id'] == token_id and metadata['active'] and metadata['ledger_ids'] == [ledger_id]
        assert client.get(path_v1, headers=headers).status_code == 200
        assert client.get(path_v1, headers=list(headers.items()) * 2).status_code == 401
        assert client.get(path_v1, params={'access_token': 'invalid'}).status_code == 401
        assert client.get(path_v1, headers={'Authorization': 'Bearer dummy'}).status_code == 401
        # 跨到有效期边界后立即拒绝，不需要实际等待。
        with monkeypatch.context() as clock:
            clock.setattr(security, 'timestamp', lambda: metadata['expires_at'])
            assert client.get(path_v1, headers=headers).status_code == 401
        backup = tmp_path / 'before-revoke.db'
        admin(path, 'backup', backup)
        admin(path, 'read-token-revoke', token_id)
        assert client.get(path_v1, headers=headers).status_code == 401
        assert json.loads(admin(path, 'read-token-list', 'analyst-owner'))[0]['revoked_at'] is not None
        assert client.get('/api/auth/session').status_code == 200

        disabled, _ = issue(path, tmp_path, [ledger_id])
        admin(path, 'user-disable', 'analyst-owner')
        assert client.get(path_v1, headers=disabled).status_code == 401
        admin(path, 'user-enable', 'analyst-owner')
        assert client.get(path_v1, headers=disabled).status_code == 401

        changed, _ = issue(path, tmp_path, [ledger_id])
        sign_in(client, 'analyst-owner', password)
        assert client.post('/api/auth/password', json={
            'old_password': password, 'new_password': secrets.token_urlsafe(24),
        }).status_code == 200
        assert client.get(path_v1, headers=changed).status_code == 401

    admin(path, 'restore', backup, '--confirm-stopped')
    assert json.loads(admin(path, 'read-token-list', 'analyst-owner')) == []
    with db.reading(path) as conn:
        assert conn.execute('SELECT COUNT(*) FROM read_token_ledgers').fetchone()[0] == 0
    with serve(path) as base, httpx.Client(base_url=base, trust_env=False) as client:
        assert client.get(path_v1, headers=headers).status_code == 401
        sign_in(client, 'analyst-owner', password)
        assert client.get(book['root'] + '/statistics').status_code == 200


def test_v4_migration_and_runtime_openapi_match(tmp_path):
    path = tmp_path / 'v4.db'
    with closing(sqlite3.connect(path)) as c:
        c.executescript(''.join(db.MIGRATIONS[:4]))
        c.execute("INSERT INTO ledgers(id,name,currency,created_at) VALUES('v4','历史合成账本','CNY','2026-01-01')")
        c.commit()
    with serve(path) as base, httpx.Client(base_url=base, trust_env=False) as client:
        assert client.get('/health').json()['schema_version'] == db.SCHEMA_VERSION
        assert client.get(V1 + '/ledgers').status_code == 401
        schema = client.get('/openapi.json').json()
        published = Path(__file__).resolve().parents[2] / 'docs' / 'openapi.json'
        assert schema == json.loads(published.read_text())
        for url in (V1 + '/ledgers', SUMMARY, ENTRIES):
            assert schema['paths'][url]['get']['security'] == [{'SpendingReadBearer': []}]
    with db.reading(path) as c:
        assert c.execute("SELECT name FROM ledgers WHERE id='v4'").fetchone()[0] == '历史合成账本'
        assert c.execute('SELECT COUNT(*) FROM read_tokens').fetchone()[0] == 0
    backup, = tmp_path.glob('pre-migrate-*.sqlite3')
    with closing(sqlite3.connect(backup)) as c:
        assert c.execute('PRAGMA user_version').fetchone()[0] == 4
        assert c.execute("SELECT name FROM ledgers WHERE id='v4'").fetchone()[0] == '历史合成账本'
