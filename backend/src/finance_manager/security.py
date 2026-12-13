"""账号管理、不可逆密码哈希及数据库会话；不提供匿名财务访问路径。"""
from dataclasses import dataclass
import hashlib
import hmac
import re
import secrets
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

from argon2 import PasswordHasher, Type
from argon2.exceptions import VerificationError, InvalidHashError
from fastapi import HTTPException
from pydantic import Field, SecretStr

from . import db
from .models import Input

SESSION_SECONDS = 72 * 60 * 60
CHALLENGE_SECONDS = 600
RATE_WINDOW = 900
# 64 MiB、3 passes、单 lane；哈希并发限制为2，避免线程池放大内存。
HASHER = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=1, hash_len=32, salt_len=16, type=Type.ID)
HASH_SLOTS = threading.BoundedSemaphore(2)
DUMMY_HASH = HASHER.hash(secrets.token_urlsafe(32))


class LoginIn(Input):
    username: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_.-]{2,63}$')
    password: SecretStr = Field(min_length=1, max_length=128)


class PasswordIn(Input):
    old_password: SecretStr = Field(min_length=1, max_length=128)
    new_password: SecretStr = Field(min_length=12, max_length=128)


def timestamp():
    return int(time.time())


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def csrf(value, purpose='session'):
    return hmac.new(value.encode(), f'finance-csrf-v1:{purpose}'.encode(), hashlib.sha256).hexdigest()


def username(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{2,63}', value):
        raise ValueError('用户名须为3–64位字母、数字、下划线、点或横线，且以字母或数字开头')
    return value.lower()


def password_policy(value):
    if not isinstance(value, str) or not 12 <= len(value) <= 128:
        raise ValueError('密码须为12–128个字符，可使用中文和短语，不会截断或自动修改')
    try:
        value.encode('utf-8')
    except UnicodeEncodeError as exc:
        raise ValueError('密码包含无效Unicode字符') from exc
    return value


def hash_password(value):
    password_policy(value)
    with HASH_SLOTS:
        return HASHER.hash(value)


def verify(encoded, value):
    try:
        with HASH_SLOTS:
            return HASHER.verify(encoded, value)
    except (VerificationError, InvalidHashError, UnicodeError):
        return False


def event(c, user_id, action):
    c.execute('INSERT INTO security_events(user_id,action,created_at) VALUES(?,?,?)', (user_id, action, db.now()))


def create_user(path, name, password):
    name = username(name)
    encoded = hash_password(password)
    with db.transaction(path) as c:
        if c.execute('SELECT 1 FROM users WHERE username=?', (name,)).fetchone():
            raise ValueError('用户名已存在')
        user_id = str(uuid4())
        c.execute('INSERT INTO users(id,username,password_hash,created_at) VALUES(?,?,?,?)', (user_id, name, encoded, db.now()))
        event(c, user_id, 'user.create.offline')
    return user_id


def _revoke_agent_key(c, user_id):
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_configs'").fetchone():
        c.execute("UPDATE agent_configs SET key_nonce=NULL, key_ciphertext=NULL, key_hint='' WHERE user_id=?", (user_id,))


def reset_password(path, name, password):
    name, encoded = username(name), hash_password(password)
    with db.transaction(path) as c:
        row = c.execute('SELECT id FROM users WHERE username=?', (name,)).fetchone()
        if not row:
            raise ValueError('用户不存在')
        c.execute('UPDATE users SET password_hash=?,credential_version=credential_version+1 WHERE id=?', (encoded, row['id']))
        c.execute('DELETE FROM auth_sessions WHERE user_id=?', (row['id'],))
        _revoke_agent_key(c, row['id'])
        event(c, row['id'], 'user.password_reset.offline')


def set_active(path, name, active):
    name = username(name)
    with db.transaction(path) as c:
        row = c.execute('SELECT id FROM users WHERE username=?', (name,)).fetchone()
        if not row:
            raise ValueError('用户不存在')
        c.execute('UPDATE users SET active=?,credential_version=credential_version+1 WHERE id=?', (int(active), row['id']))
        c.execute('DELETE FROM auth_sessions WHERE user_id=?', (row['id'],))
        if not active:
            _revoke_agent_key(c, row['id'])
        event(c, row['id'], 'user.enable.offline' if active else 'user.disable.offline')


def claim_ledger(path, ledger_id, name):
    name = username(name)
    with db.transaction(path) as c:
        owner = c.execute('SELECT id FROM users WHERE username=? AND active=1', (name,)).fetchone()
        row = c.execute('SELECT owner_user_id FROM ledgers WHERE id=?', (ledger_id,)).fetchone()
        if not owner or not row:
            raise ValueError('账本或有效用户不存在')
        if row['owner_user_id'] is not None:
            raise ValueError('账本已有归属，拒绝隐式转移')
        c.execute('UPDATE ledgers SET owner_user_id=? WHERE id=? AND owner_user_id IS NULL', (owner['id'], ledger_id))
        event(c, owner['id'], 'ledger.claim.offline')
        c.execute('INSERT INTO audit_events(ledger_id,entity_id,action,detail,created_at,actor_user_id) VALUES(?,?,?,?,?,?)',
                  (ledger_id, ledger_id, 'ledger.claim.offline', '{"source":"offline-admin","assigned_owner_user_id":"'+owner['id']+'"}', db.now(), None))


@dataclass(frozen=True)
class Config:
    origin: str
    authority: str
    secure: bool
    cookie: str
    challenge_cookie: str

    @classmethod
    def make(cls, mode, origin):
        parsed = urlsplit(origin)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ('', '/'):
            raise ValueError('APP_ORIGIN 须为明确站点来源，不含路径、凭据、查询或片段')
        if mode not in ('development', 'production'):
            raise ValueError('APP_MODE 必须为 development 或 production')
        if mode == 'production' and parsed.scheme != 'https':
            raise ValueError('生产模式 APP_ORIGIN 必须为 HTTPS')
        if mode == 'development' and parsed.scheme == 'http' and parsed.hostname not in ('localhost', '127.0.0.1', '::1'):
            raise ValueError('非Secure Cookie仅允许本地回环HTTP开发')
        host = parsed.hostname.lower()
        if ':' in host:
            host = f'[{host}]'
        port = parsed.port
        authority = host + (f':{port}' if port and port != (443 if parsed.scheme == 'https' else 80) else '')
        secure = parsed.scheme == 'https'
        return cls(f'{parsed.scheme}://{authority}', authority, secure,
                   '__Host-fm_session' if secure else 'fm_session', '__Host-fm_login' if secure else 'fm_login')


def set_cookie(response, config, name, token, seconds):
    response.set_cookie(name, token, max_age=seconds, httponly=True, secure=config.secure, samesite='strict', path='/')


def delete_cookie(response, config, name):
    response.delete_cookie(name, httponly=True, secure=config.secure, samesite='strict', path='/')


def require_origin(request, config):
    if request.headers.get('origin') != config.origin:
        raise HTTPException(403, '写操作须来自配置的同源站点')


def challenge(path):
    token = secrets.token_urlsafe(32)
    now = timestamp()
    with db.transaction(path) as c:
        c.execute('DELETE FROM login_challenges WHERE expires_at<=?', (now,))
        c.execute('DELETE FROM login_challenges WHERE token_hash IN (SELECT token_hash FROM login_challenges ORDER BY expires_at DESC LIMIT -1 OFFSET 4999)')
        c.execute('DELETE FROM auth_sessions WHERE expires_at<=?', (now,))
        c.execute('INSERT INTO login_challenges VALUES(?,?)', (digest(token), now + CHALLENGE_SECONDS))
    return token


def check_challenge(path, request, config):
    require_origin(request, config)
    token = request.cookies.get(config.challenge_cookie, '')
    supplied = request.headers.get('x-csrf-token', '')
    with db.reading(path) as c:
        found = c.execute('SELECT 1 FROM login_challenges WHERE token_hash=? AND expires_at>?', (digest(token), timestamp())).fetchone()
    if not token or not found or not hmac.compare_digest(supplied.encode(), csrf(token, 'login').encode()):
        raise HTTPException(403, '登录校验已失效，请刷新登录表单')
    return token


def authenticate(path, request, config):
    token = request.cookies.get(config.cookie, '')
    with db.reading(path) as c:
        row = c.execute('''SELECT u.id,u.username,s.expires_at FROM auth_sessions s JOIN users u ON u.id=s.user_id
           WHERE s.token_hash=? AND s.expires_at>? AND u.active=1 AND u.credential_version=s.credential_version''', (digest(token), timestamp())).fetchone()
    if not token or not row:
        raise HTTPException(401, '请登录，或会话已过期')
    if request.method not in ('GET', 'HEAD', 'OPTIONS'):
        require_origin(request, config)
        if not hmac.compare_digest(request.headers.get('x-csrf-token', '').encode(), csrf(token).encode()):
            raise HTTPException(403, '请求校验失效，请刷新页面后重试')
    return dict(row)


def login(path, request, config, data):
    challenge_token = check_challenge(path, request, config)
    name = data.username.lower()
    ip = request.client.host if request.client else 'unknown'
    name_key, now = digest(name), timestamp()
    with db.transaction(path) as c:
        c.execute('DELETE FROM login_attempts WHERE occurred_at<=?', (now - RATE_WINDOW,))
        checks = [
            ('username_key=? AND ip=?', (name_key, ip), 5),
            ('username_key=?', (name_key,), 10), ('ip=?', (ip,), 30),
        ]
        for where, params, maximum in checks:
            if c.execute(f'SELECT COUNT(*) FROM login_attempts WHERE {where}', params).fetchone()[0] >= maximum:
                raise HTTPException(429, '尝试过于频繁，请15分钟后再试', headers={'Retry-After': str(RATE_WINDOW)})
        attempt = c.execute('INSERT INTO login_attempts(ip,username_key,occurred_at) VALUES(?,?,?)', (ip, name_key, now)).lastrowid
        row = c.execute('SELECT * FROM users WHERE username=?', (name,)).fetchone()
    # sync路由线程中完成密码工作；保留失败预留记录使并发尝试受限。
    valid = verify(row['password_hash'] if row else DUMMY_HASH, data.password.get_secret_value())
    if not row or not valid or not row['active']:
        raise HTTPException(401, '用户名或密码错误')
    token = secrets.token_urlsafe(32)
    with db.transaction(path) as c:
        fresh = c.execute('SELECT * FROM users WHERE id=?', (row['id'],)).fetchone()
        if not fresh['active'] or fresh['credential_version'] != row['credential_version']:
            raise HTTPException(401, '用户名或密码错误')
        if HASHER.check_needs_rehash(fresh['password_hash']):
            c.execute('UPDATE users SET password_hash=? WHERE id=?', (hash_password(data.password.get_secret_value()), row['id']))
        old = request.cookies.get(config.cookie, '')
        issued_at = timestamp()
        expires_at = issued_at + SESSION_SECONDS
        c.execute('DELETE FROM auth_sessions WHERE token_hash=? OR expires_at<=?', (digest(old), issued_at))
        c.execute('DELETE FROM login_challenges WHERE token_hash=?', (digest(challenge_token),))
        c.execute('DELETE FROM login_attempts WHERE username_key=? AND ip=?', (name_key, ip))
        c.execute('DELETE FROM auth_sessions WHERE token_hash IN (SELECT token_hash FROM auth_sessions WHERE user_id=? ORDER BY created_at DESC LIMIT -1 OFFSET 9)', (row['id'],))
        c.execute('INSERT INTO auth_sessions VALUES(?,?,?,?,?)', (digest(token), row['id'], row['credential_version'], issued_at, expires_at))
        event(c, row['id'], 'login.success')
    return token, {'id': row['id'], 'username': row['username'], 'expires_at': expires_at}


def change_password(path, user, data):
    password_policy(data.new_password.get_secret_value())
    with db.reading(path) as c:
        row = c.execute('SELECT * FROM users WHERE id=?', (user['id'],)).fetchone()
    if not verify(row['password_hash'], data.old_password.get_secret_value()):
        raise HTTPException(400, '当前密码不正确')
    encoded = hash_password(data.new_password.get_secret_value())
    with db.transaction(path) as c:
        fresh = c.execute('SELECT * FROM users WHERE id=?', (user['id'],)).fetchone()
        if not fresh['active'] or fresh['credential_version'] != row['credential_version']:
            raise HTTPException(401, '会话已失效，请重新登录')
        c.execute('UPDATE users SET password_hash=?,credential_version=credential_version+1 WHERE id=?', (encoded, user['id']))
        c.execute('DELETE FROM auth_sessions WHERE user_id=?', (user['id'],))
        event(c, user['id'], 'password.change')
