"""签发、撤销和验证限定账本的 v1 只读凭据。"""
import json
import os
from pathlib import Path
import re
import secrets
from uuid import uuid4

from fastapi import HTTPException

from . import db, security

PREFIX = "fm_read_v1_"
API_PREFIX = "/api/v1"


def is_read_authorization(value: str) -> bool:
    parts = value.split()
    return len(parts) >= 2 and parts[0].lower() == "bearer" and parts[1].startswith(PREFIX)


def issue(path, username, ledger_ids, hours, output):
    username = security.username(username)
    ids = sorted(set(ledger_ids))
    if not ids or not 1 <= hours <= 720:
        raise ValueError("至少指定一本账本，有效期须为 1–720 小时")
    token_id = str(uuid4())
    token = PREFIX + secrets.token_urlsafe(32)
    output = Path(output)
    created_file = False
    try:
        with db.transaction(path) as c:
            user = c.execute(
                "SELECT id,credential_version FROM users WHERE username=? AND active=1", (username,)
            ).fetchone()
            if user is None:
                raise ValueError("有效用户不存在")
            owner = user["id"]
            count = c.execute("""
                SELECT COUNT(*) FROM ledgers
                WHERE owner_user_id=? AND id IN (SELECT value FROM json_each(?))
            """, (owner, json.dumps(ids))).fetchone()[0]
            if count != len(ids):
                raise ValueError("指定账本不存在或不属于该用户")
            expires_at = security.timestamp() + hours * 3600
            c.execute("""
                INSERT INTO read_tokens(id,token_hash,user_id,credential_version,expires_at)
                VALUES(?,?,?,?,?)
            """, (token_id, security.digest(token), owner, user["credential_version"], expires_at))
            c.executemany("INSERT INTO read_token_ledgers VALUES(?,?)", ((token_id, item) for item in ids))
            security.event(c, owner, "read_token.issue:" + token_id)
            fd = os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            created_file = True
            with os.fdopen(fd, "w", encoding="ascii") as file:
                file.write(token + "\n")
    except BaseException:
        if created_file:
            output.unlink(missing_ok=True)
        raise
    return {"id": token_id, "ledger_ids": ids, "expires_at": expires_at}


def list_tokens(path, username):
    with db.reading(path) as c:
        user = c.execute(
            "SELECT id,active,credential_version FROM users WHERE username=?", (security.username(username),)
        ).fetchone()
        if user is None:
            raise ValueError("用户不存在")
        now = security.timestamp()
        items = []
        for row in c.execute("""
            SELECT id,expires_at,revoked_at,credential_version FROM read_tokens
            WHERE user_id=? ORDER BY expires_at,id
        """, (user["id"],)):
            ids = [item[0] for item in c.execute(
                "SELECT ledger_id FROM read_token_ledgers WHERE token_id=? ORDER BY ledger_id", (row["id"],)
            )]
            items.append({
                "id": row["id"], "ledger_ids": ids, "expires_at": row["expires_at"], "revoked_at": row["revoked_at"],
                "active": bool(user["active"] and row["credential_version"] == user["credential_version"]
                               and row["revoked_at"] is None and row["expires_at"] > now),
            })
        return items


def revoke(path, token_id):
    with db.transaction(path) as c:
        row = c.execute("SELECT user_id,revoked_at FROM read_tokens WHERE id=?", (token_id,)).fetchone()
        if row is None:
            raise ValueError("只读令牌不存在")
        if row["revoked_at"] is None:
            c.execute("UPDATE read_tokens SET revoked_at=? WHERE id=?", (security.timestamp(), token_id))
            security.event(c, row["user_id"], "read_token.revoke:" + token_id)


def authorized_ledgers(c, token):
    grant = None
    if token and re.fullmatch(PREFIX + r"[A-Za-z0-9_-]{43}", token):
        grant = c.execute("""
            SELECT t.id,t.user_id FROM read_tokens AS t
            JOIN users AS u ON u.id=t.user_id
            WHERE t.token_hash=? AND t.revoked_at IS NULL AND t.expires_at>?
              AND u.active=1 AND u.credential_version=t.credential_version
        """, (security.digest(token), security.timestamp())).fetchone()
    if grant is None:
        raise HTTPException(401, "只读令牌缺失、无效或已失效", headers={"WWW-Authenticate": "Bearer"})
    return c.execute("""
        SELECT l.id,l.name,l.currency FROM read_token_ledgers AS g
        JOIN ledgers AS l ON l.id=g.ledger_id
        WHERE g.token_id=? AND l.owner_user_id=? ORDER BY l.id
    """, (grant["id"], grant["user_id"])).fetchall()
