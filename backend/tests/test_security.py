from http.cookies import SimpleCookie
import json
import secrets
import sqlite3

from fastapi.testclient import TestClient
import pytest

from finance_manager import db, security
from finance_manager.admin import restore
from finance_manager.api import create_app
from conftest import post, sign_in, tx


def new_client(path, secure=False):
    origin='https://localhost:8000' if secure else 'http://localhost:8000'
    return TestClient(create_app(str(path),mode='production' if secure else 'development',public_origin=origin),base_url=origin,headers={'Origin':origin})


def attempt(client, username, password):
    challenge=client.get('/api/auth/csrf')
    return client.post('/api/auth/login',json={'username':username,'password':password},headers={'X-CSRF-Token':challenge.json()['csrf_token']})


def test_password_hash_policy_random_salts_and_unicode(tmp_path):
    path=str(tmp_path/'password.db');db.initialize(path)
    value=secrets.token_urlsafe(20)+' 中文短语'
    security.create_user(path,'Alpha',value);security.create_user(path,'Bravo',value)
    with db.reading(path) as c: rows=c.execute('SELECT password_hash FROM users').fetchall()
    hashes=[r[0] for r in rows]
    assert hashes[0]!=hashes[1]
    assert all(h.startswith('$argon2id$v=19$m=65536,t=3,p=1$') for h in hashes)
    assert all(security.verify(h,value) for h in hashes)
    for bad in ('short','x'*129):
        with pytest.raises(ValueError):security.create_user(path,'invalid',bad)


def test_login_generic_errors_persistent_limiter_and_expiry(tmp_path,monkeypatch):
    path=tmp_path/'rate.db'
    with new_client(path) as c:
        password=secrets.token_urlsafe(24);security.create_user(str(path),'known-user',password)
        known=attempt(c,'known-user',secrets.token_urlsafe(24))
        unknown=attempt(c,'unknown-user',secrets.token_urlsafe(24))
        assert known.status_code==unknown.status_code==401
        assert known.json()==unknown.json()
        for _ in range(4):assert attempt(c,'known-user','wrong').status_code==401
        limited=attempt(c,'known-user',password)
        assert limited.status_code==429 and limited.headers['retry-after']=='900'
    with new_client(path) as other:
        assert attempt(other,'known-user',password).status_code==429
        now=security.timestamp();monkeypatch.setattr(security,'timestamp',lambda:now+901)
        assert attempt(other,'known-user',password).status_code==200


@pytest.mark.parametrize('secure',[False,True])
def test_cookie_flags_rotation_hash_storage_logout(tmp_path,secure):
    path=tmp_path/'sessions.db'
    with new_client(path,secure) as c:
        password=secrets.token_urlsafe(24);security.create_user(str(path),'session-user',password)
        first=sign_in(c,'session-user',password)
        name='__Host-fm_session' if secure else 'fm_session'
        jar=SimpleCookie()
        for header in first.headers.get_list('set-cookie'): jar.load(header)
        attrs=jar[name]
        assert bool(attrs['httponly'])
        assert bool(attrs['secure'])==secure
        assert attrs['samesite'].lower()=='strict' and attrs['path']=='/' and not attrs['domain']
        assert attrs['max-age']=='259200'
        old=c.cookies.get(name)
        second=sign_in(c,'session-user',password);new=c.cookies.get(name)
        if old==new:pytest.fail('登录必须轮换会话')
        with db.reading(str(path)) as connection:
            rows=connection.execute('SELECT * FROM auth_sessions').fetchall()
            assert len(rows)==1
            assert rows[0]['token_hash']==security.digest(new)
            if new in json.dumps(dict(rows[0])):pytest.fail('数据库不得存明文会话')
        c.cookies.set(name,old,domain='localhost.local',path='/')
        assert c.get('/api/ledgers').status_code==401
        c.cookies.clear();c.cookies.set(name,new,domain='localhost.local',path='/')
        c.headers['X-CSRF-Token']=second.json()['csrf_token']
        assert c.get('/api/auth/session').status_code==200
        assert c.post('/api/auth/logout').status_code==200
        c.cookies.set(name,new,domain='localhost.local',path='/')
        assert c.get('/api/ledgers').status_code==401


def test_session_expires_72_hours_after_each_login_without_refreshing(tmp_path, monkeypatch):
    path = tmp_path / 'session-expiry.db'
    first_login_at = 1_800_000_000
    now = first_login_at
    monkeypatch.setattr(security, 'timestamp', lambda: now)

    with new_client(path, secure=True) as client:
        password = secrets.token_urlsafe(24)
        security.create_user(str(path), 'session-user', password)
        cookie_name = '__Host-fm_session'

        first = sign_in(client, 'session-user', password)
        assert first.json()['user']['expires_at'] == first_login_at + 259_200
        first_cookie = client.cookies[cookie_name]

        now = second_login_at = first_login_at + 86_400
        second = sign_in(client, 'session-user', password)
        expires_at = second_login_at + 259_200
        assert second.json()['user']['expires_at'] == expires_at
        cookies = SimpleCookie()
        for header in second.headers.get_list('set-cookie'):
            cookies.load(header)
        assert cookies[cookie_name]['max-age'] == '259200'
        assert client.get('/api/auth/session', headers={'Cookie': f'{cookie_name}={first_cookie}'}).status_code == 401

        now = expires_at - 1
        refreshed = client.get('/api/auth/session')
        assert refreshed.status_code == 200
        assert refreshed.json()['user']['expires_at'] == expires_at
        ledger_list = client.get('/api/ledgers')
        assert ledger_list.status_code == 200
        if 'set-cookie' in refreshed.headers or 'set-cookie' in ledger_list.headers:
            pytest.fail('刷新和普通请求不得重新设置会话 Cookie')

        now = expires_at
        assert client.get('/api/auth/session').status_code == 401
        client.get('/api/auth/csrf')
        with db.reading(str(path)) as connection:
            assert connection.execute('SELECT COUNT(*) FROM auth_sessions').fetchone()[0] == 0


def test_csrf_login_session_origin_host_forwarded_and_cache(client,book):
    path=client.database_path
    with new_client(path) as anonymous:
        assert anonymous.get('/api/ledgers').status_code==401
        assert anonymous.post('/api/ledgers',json={'name':'x'}).status_code==401
        csrf=anonymous.get('/api/auth/csrf').json()['csrf_token']
        assert anonymous.post('/api/auth/login',json={'username':'fixture-user','password':'irrelevant'}).status_code==403
        assert anonymous.post('/api/auth/login',json={'username':'fixture-user','password':'irrelevant'},headers={'Origin':'https://evil.invalid','X-CSRF-Token':csrf}).status_code==403
    original=client.headers.pop('X-CSRF-Token')
    assert client.post('/api/ledgers',json={'name':'禁止无CSRF'}).status_code==403
    client.headers['X-CSRF-Token']='wrong'
    assert client.post('/api/auth/logout').status_code==403
    client.headers['X-CSRF-Token']=original
    for origin in ('null','http://localhost:8000.evil.invalid','https://evil.invalid'):
        assert client.post('/api/ledgers',json={'name':'禁止跨域'},headers={'Origin':origin}).status_code==403
    del client.headers['Origin']
    assert client.post('/api/ledgers',json={'name':'禁止无来源'}).status_code==403
    client.headers['Origin']='http://localhost:8000'
    assert client.get('/api/ledgers',headers={'Host':'evil.invalid'}).status_code==403
    assert client.get('/api/ledgers',headers={'Sec-Fetch-Site':'cross-site'}).status_code==403
    assert client.post('/api/ledgers',json={'name':'转发头不可信'},headers={'Origin':'https://evil.invalid','X-Forwarded-Host':'localhost:8000','X-Forwarded-Proto':'http'}).status_code==403
    for endpoint in ['/api/auth/session','/api/auth/csrf',book['root']+'/excel/export',book['root']+'/statistics',book['root']+'/audit']:
        response=client.get(endpoint)
        assert response.headers['cache-control']=='no-store'
    assert client.get('/api/auth/session').json()['user']['username']=='fixture-user'


def test_all_financial_resources_are_per_user(client,book):
    password=secrets.token_urlsafe(24)
    security.create_user(client.database_path,'other-user',password)
    expense=tx(client,book).json()['item']['id']
    exported=client.get(book['root']+'/excel/export').content
    with new_client(client.database_path) as other:
        sign_in(other,'other-user',password)
        assert other.get('/api/ledgers').json()==[]
        own=post(other,'/api/ledgers',{'name':'用户B账本'})
        assert own['owner_user_id']!=book['ledger']['owner_user_id']
        root=book['root']
        for suffix in ('','/accounts','/categories','/transactions',f'/transactions/{expense}','/balances','/statistics','/audit','/excel/template','/excel/export'):
            assert other.get(root+suffix).status_code==404,suffix
        for suffix,data in [('/accounts',{'external_key':'b','name':'x'}),('/categories',{'external_key':'x','name':'x','kind':'income'}),('/transactions',{'external_key':'x','kind':'expense','date':'2026-01-01','amount':'1'}),(f'/transactions/{expense}/void',{'reason':'禁止'})]:
            assert other.post(root+suffix,json=data).status_code==404,suffix
        for dry in ('true','false'):
            response=other.post(root+'/excel/import?dry_run='+dry,files={'file':('x.xlsx',exported)})
            assert response.status_code==404
        target=f"/api/ledgers/{own['id']}"
        assert other.post(target+'/transactions',json={'external_key':'cross','kind':'income','date':'2026-01-01','amount':'1','destination_account_id':book['bank'],'category_id':book['income']}).status_code==422
    assert len(client.get('/api/ledgers').json())==1
    events=client.get(book['root']+'/audit').json()['items']
    assert all(e['actor_user_id']==client.user_id for e in events)


def test_password_change_reset_disable_revoke_every_session(tmp_path):
    path=tmp_path/'revoke.db'
    with new_client(path) as a,new_client(path) as b:
        first=secrets.token_urlsafe(24);second=secrets.token_urlsafe(24);third=secrets.token_urlsafe(24)
        security.create_user(str(path),'revoke-user',first)
        sign_in(a,'revoke-user',first);sign_in(b,'revoke-user',first)
        assert a.post('/api/auth/password',json={'old_password':'incorrect','new_password':second}).status_code==400
        assert a.post('/api/auth/password',json={'old_password':first,'new_password':'short'}).status_code==422
        assert a.post('/api/auth/password',json={'old_password':first,'new_password':second}).status_code==200
        assert a.get('/api/ledgers').status_code==b.get('/api/ledgers').status_code==401
        assert attempt(a,'revoke-user',first).status_code==401
        sign_in(a,'revoke-user',second);sign_in(b,'revoke-user',second)
        security.reset_password(str(path),'revoke-user',third)
        assert a.get('/api/ledgers').status_code==b.get('/api/ledgers').status_code==401
        sign_in(a,'revoke-user',third)
        security.set_active(str(path),'revoke-user',False)
        assert a.get('/api/ledgers').status_code==401
        assert attempt(a,'revoke-user',third).status_code==401
        security.set_active(str(path),'revoke-user',True)
        assert a.get('/api/ledgers').status_code==401
        assert attempt(a,'revoke-user',third).status_code==200


def test_legacy_migration_backup_claim_preserves_finance_and_restore(tmp_path):
    path=tmp_path/'legacy-v1.db'
    with sqlite3.connect(path) as c:
        c.executescript(db.SCHEMA_V1)
        c.execute("INSERT INTO ledgers VALUES('legacy','旧账本','CNY','2026-01-01')")
        c.execute("INSERT INTO accounts VALUES('account','legacy','bank','旧账户','bank',100001)")
        c.execute("INSERT INTO audit_events(ledger_id,entity_id,action,detail,created_at) VALUES('legacy','legacy','legacy.audit','{}','2026-01-01')")
    db.initialize(str(path));backups=list(tmp_path.glob('pre-migrate-*.sqlite3'))
    assert len(backups)==1
    with sqlite3.connect(backups[0]) as c:
        assert c.execute('PRAGMA user_version').fetchone()[0]==1
        assert c.execute('SELECT opening_cents FROM accounts').fetchone()[0]==100001
    with new_client(path) as c:
        password=secrets.token_urlsafe(24);security.create_user(str(path),'owner-user',password);sign_in(c,'owner-user',password)
        assert c.get('/api/ledgers').json()==[]
        assert c.get('/api/ledgers/legacy').status_code==404
        security.claim_ledger(str(path),'legacy','owner-user')
        assert c.get('/api/ledgers/legacy/balances').json()['net_balance']=='1000.01'
        assert c.get('/api/ledgers/legacy/audit').json()['items'][0]['actor_user_id'] is None
        with pytest.raises(ValueError):security.claim_ledger(str(path),'legacy','owner-user')
        saved=tmp_path/'current-backup.sqlite3';db.backup(str(path),str(saved))
        post(c,'/api/ledgers',{'name':'备份后'})
        restore(str(path),str(saved))
        assert c.get('/api/ledgers').status_code==401
        sign_in(c,'owner-user',password)
        assert len(c.get('/api/ledgers').json())==1
        assert c.get('/api/ledgers/legacy/balances').json()['net_balance']=='1000.01'
        with db.reading(str(path)) as connection:assert [r[0] for r in connection.execute('SELECT version FROM schema_migrations ORDER BY version')]==list(range(1, db.SCHEMA_VERSION + 1))


def test_migration_failure_is_atomic_and_keeps_backup(tmp_path,monkeypatch):
    path=tmp_path/'failure.db'
    with sqlite3.connect(path) as c:c.executescript(db.SCHEMA_V1)
    migrations = list(db.MIGRATIONS)
    migrations[1] += '\nTHIS IS INVALID SQL;'
    monkeypatch.setattr(db, 'MIGRATIONS', tuple(migrations))
    with pytest.raises(sqlite3.Error):db.initialize(str(path))
    with sqlite3.connect(path) as c:
        assert c.execute('PRAGMA user_version').fetchone()[0]==1
        assert not c.execute("SELECT 1 FROM sqlite_master WHERE name='users'").fetchone()
    assert len(list(tmp_path.glob('pre-migrate-*.sqlite3')))==1


def test_offline_admin_getpass_and_no_password_arguments(tmp_path,monkeypatch,capsys):
    from finance_manager import admin
    import sys
    path=tmp_path/'cli-users.db';db.initialize(str(path))
    password=secrets.token_urlsafe(24)
    monkeypatch.setattr(sys.stdin,'isatty',lambda:True)
    monkeypatch.setattr(admin.getpass,'getpass',lambda prompt:password)
    monkeypatch.setattr(sys,'argv',['finance-admin','--database',str(path),'user-create','cli-user'])
    admin.main();output=capsys.readouterr()
    if password in output.out+output.err:pytest.fail('管理命令泄露密码')
    with db.reading(str(path)) as c:assert c.execute('SELECT COUNT(*) FROM users').fetchone()[0]==1
    monkeypatch.setattr(sys,'argv',['finance-admin','--database',str(path),'user-create','other','--password','forbidden'])
    with pytest.raises(SystemExit):admin.main()
