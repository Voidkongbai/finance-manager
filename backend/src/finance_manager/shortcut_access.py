"""签发、撤销和验证用于 iPhone 快捷指令的最小权限令牌。"""
from __future__ import annotations

import re
import secrets
from typing import Any
from uuid import uuid4

from fastapi import HTTPException

from . import db, security
from .models import DomainError

PREFIX = "fm_shortcut_v1_"
API_PREFIX = "/api/shortcut"
MAX_ACTIVE_TOKENS = 20


def is_shortcut_authorization(value: str) -> bool:
    parts = value.split()
    return len(parts) >= 2 and parts[0].lower() == "bearer" and parts[1].startswith(PREFIX)


def create_token(
    path: str,
    user_id: str,
    name: str,
    default_ledger_id: str | None = None,
) -> dict[str, Any]:
    cleaned_name = (name or "").strip()
    if not cleaned_name or len(cleaned_name) > 60:
        raise DomainError("令牌名称须为 1–60 个字符")

    token_id = str(uuid4())
    token = PREFIX + secrets.token_urlsafe(32)
    created_at = db.now()

    with db.transaction(path) as c:
        user = c.execute(
            "SELECT id,credential_version FROM users WHERE id=? AND active=1",
            (user_id,),
        ).fetchone()
        if user is None:
            raise DomainError("有效用户不存在", 401)
        active_count = c.execute(
            "SELECT COUNT(*) FROM shortcut_tokens WHERE user_id=? AND revoked_at IS NULL AND credential_version=?",
            (user_id, user["credential_version"]),
        ).fetchone()[0]
        if active_count >= MAX_ACTIVE_TOKENS:
            raise DomainError(f"最多同时保留 {MAX_ACTIVE_TOKENS} 个有效快捷指令令牌，请先吊销旧令牌")

        ledger_id = (default_ledger_id or "").strip() or None
        ledger_name = ""
        if ledger_id:
            book = c.execute(
                "SELECT id,name FROM ledgers WHERE id=? AND owner_user_id=?",
                (ledger_id, user_id),
            ).fetchone()
            if book is None:
                raise DomainError("默认账本不存在或无权访问", 404)
            ledger_name = book["name"]

        c.execute(
            """INSERT INTO shortcut_tokens
               (id,token_hash,user_id,credential_version,name,default_ledger_id,created_at,last_used_at,revoked_at)
               VALUES(?,?,?,?,?,?,?,NULL,NULL)""",
            (
                token_id,
                security.digest(token),
                user_id,
                user["credential_version"],
                cleaned_name,
                ledger_id,
                created_at,
            ),
        )
        security.event(c, user_id, "shortcut_token.create:" + token_id)

    return {
        "id": token_id,
        "name": cleaned_name,
        "default_ledger_id": ledger_id,
        "default_ledger_name": ledger_name,
        "token": token,
        "created_at": created_at,
        "last_used_at": None,
        "revoked_at": None,
        "active": True,
    }


def list_tokens(path: str, user_id: str) -> list[dict[str, Any]]:
    with db.reading(path) as c:
        user = c.execute(
            "SELECT id,active,credential_version FROM users WHERE id=?",
            (user_id,),
        ).fetchone()
        if user is None:
            return []
        rows = c.execute(
            """SELECT t.id,t.name,t.default_ledger_id,l.name AS default_ledger_name,
                      t.created_at,t.last_used_at,t.revoked_at,t.credential_version
               FROM shortcut_tokens t
               LEFT JOIN ledgers l ON l.id = t.default_ledger_id AND l.owner_user_id = t.user_id
               WHERE t.user_id=?
               ORDER BY (t.revoked_at IS NOT NULL), t.created_at DESC, t.id""",
            (user_id,),
        ).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            active = bool(
                user["active"]
                and row["credential_version"] == user["credential_version"]
                and row["revoked_at"] is None
            )
            items.append({
                "id": row["id"],
                "name": row["name"],
                "default_ledger_id": row["default_ledger_id"],
                "default_ledger_name": row["default_ledger_name"] or "",
                "created_at": row["created_at"],
                "last_used_at": row["last_used_at"],
                "revoked_at": row["revoked_at"],
                "active": active,
            })
        return items


def revoke_token(path: str, user_id: str, token_id: str) -> dict[str, Any]:
    with db.transaction(path) as c:
        row = c.execute(
            "SELECT id,revoked_at FROM shortcut_tokens WHERE id=? AND user_id=?",
            (token_id, user_id),
        ).fetchone()
        if row is None:
            raise DomainError("快捷指令令牌不存在", 404)
        if row["revoked_at"] is None:
            c.execute(
                "UPDATE shortcut_tokens SET revoked_at=? WHERE id=? AND user_id=?",
                (security.timestamp(), token_id, user_id),
            )
            security.event(c, user_id, "shortcut_token.revoke:" + token_id)
    return {"ok": True}


def authenticate_token(path: str, token: str | None) -> dict[str, Any]:
    grant = None
    if token and re.fullmatch(PREFIX + r"[A-Za-z0-9_-]{43}", token):
        with db.transaction(path) as c:
            grant = c.execute(
                """SELECT t.id AS token_id, t.user_id, t.name, t.default_ledger_id, u.username
                   FROM shortcut_tokens AS t
                   JOIN users AS u ON u.id = t.user_id
                   WHERE t.token_hash=? AND t.revoked_at IS NULL
                     AND u.active=1 AND u.credential_version=t.credential_version""",
                (security.digest(token),),
            ).fetchone()
            if grant is not None:
                c.execute(
                    "UPDATE shortcut_tokens SET last_used_at=? WHERE id=?",
                    (db.now(), grant["token_id"]),
                )
    if grant is None:
        raise HTTPException(401, "快捷指令令牌缺失、无效或已吊销", headers={"WWW-Authenticate": "Bearer"})
    return dict(grant)
