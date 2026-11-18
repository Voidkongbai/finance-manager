"""离线盘点、预检、合并和停用资金账户。"""
from collections import defaultdict
from pathlib import Path
from datetime import datetime, timezone
from uuid import uuid4

from . import db, security, service
from .models import display


def _inventory(c, username):
    if c.execute("PRAGMA user_version").fetchone()[0] != db.SCHEMA_VERSION:
        raise ValueError("请先执行 init 升级数据库模式")
    user = c.execute("SELECT id FROM users WHERE username=?", (security.username(username),)).fetchone()
    if not user:
        raise ValueError("用户不存在")
    rows = c.execute("""
        SELECT s.id,s.name,s.type,s.opening_cents,s.merged_into_id,s.archived_at,s.origin_ledger_id,origin.currency,
               a.id AS alias_id,a.external_key,book.id AS ledger_id,book.name AS ledger_name
        FROM ledgers AS origin
        JOIN shared_accounts AS s ON s.origin_ledger_id=origin.id
        LEFT JOIN account_links AS link ON link.shared_account_id=s.id
        LEFT JOIN accounts AS a ON a.id=link.account_id
        LEFT JOIN ledgers AS book ON book.id=a.ledger_id
        WHERE origin.owner_user_id=?
        ORDER BY origin.currency,s.name,s.id,book.id,a.id
    """, (user["id"],))
    items = {}
    for row in rows:
        item = items.setdefault(row["id"], {
            **{key: row[key] for key in ("id", "name", "type", "currency", "merged_into_id", "archived_at", "origin_ledger_id")},
            "opening_balance": display(row["opening_cents"]), "aliases": [],
        })
        if row["alias_id"] is not None:
            item["aliases"].append({key: row[key] for key in ("alias_id", "external_key", "ledger_id", "ledger_name")})
    return items


def _conflict(items):
    if len({item["currency"] for item in items}) != 1:
        return "币种不同"
    if len({item["name"] for item in items}) != 1:
        return "账户名称不同"
    if items[0]["name"] in {"未指定", "未指定账户"}:
        return "账本占位须单独保留"
    if len({item["type"] for item in items}) != 1:
        return "账户类型不同"
    if any(item["opening_balance"] != "0.00" for item in items):
        return "含非零开户余额"
    ledgers = [ref["ledger_id"] for item in items for ref in item["aliases"]]
    if len(ledgers) != len(set(ledgers)):
        return "含同一本账本的多个引用"
    return None


def plan(c, username):
    items = _inventory(c, username)
    by_name = defaultdict(list)
    for item in items.values():
        if item["merged_into_id"] is None and item["archived_at"] is None:
            by_name[(item["currency"], item["name"])].append(item)
    candidates, kept = [], []
    for matching in by_name.values():
        ids = [item["id"] for item in matching]
        conflict = _conflict(matching) if len(matching) > 1 else "同币种内无其他同名账户"
        if conflict:
            kept.append({"ids": ids, "reason": conflict})
        else:
            candidates.append(ids)
    return {"accounts": list(items.values()), "candidate_groups": candidates, "kept_groups": kept}


def _validate(c, username, groups):
    items = _inventory(c, username)
    if not isinstance(groups, list) or not groups:
        raise ValueError("映射须为非空 JSON 二维数组，每组首项为保留的账户 ID")
    approved = []
    seen = set()
    for ids in groups:
        if (not isinstance(ids, list) or len(ids) < 2
                or any(not isinstance(item, str) or not item for item in ids)):
            raise ValueError("每组须提供至少两个明确的账户 ID")
        if len(set(ids)) != len(ids) or set(ids) & seen:
            raise ValueError("映射中账户 ID 重复")
        seen.update(ids)
        if any(account_id not in items for account_id in ids):
            raise ValueError("映射含不存在、未认领或非指定用户的账户 ID")
        first, *rest = [items[account_id] for account_id in ids]
        if any(item["archived_at"] for item in (first, *rest)):
            raise ValueError("不能合并已停用的账户")
        if first["merged_into_id"] or any(item["merged_into_id"] not in (None, first["id"]) for item in rest):
            raise ValueError("映射含已归并到其他账户的 ID")
        active = [item for item in rest if item["merged_into_id"] is None]
        if active:
            conflict = _conflict([first, *active])
            if conflict:
                raise ValueError(f"组 {first['id']} 无法合并，原因是{conflict}")
            approved.append((first, active))
    return approved


def merge(path, username, groups, *, dry_run=False, destination=None):
    with db.transaction(path) as c:
        approved = _validate(c, username, groups)
        mappings = [[target["id"], *(item["id"] for item in sources)] for target, sources in approved]
        if dry_run or not approved:
            return {"dry_run": dry_run, "groups": mappings, "backup": None}
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        if destination is None:
            destination = str(Path(path).resolve().parent / f"pre-account-merge-{stamp}-{uuid4().hex[:8]}.sqlite3")
        backup = db.backup(path, destination)
        for target, sources in approved:
            for source in sources:
                c.execute("UPDATE account_links SET shared_account_id=? WHERE shared_account_id=?", (target["id"], source["id"]))
                c.execute("UPDATE shared_accounts SET merged_into_id=? WHERE id=? OR merged_into_id=?", (
                    target["id"], source["id"], source["id"],
                ))
            affected = {ref["ledger_id"] for item in [target, *sources] for ref in item["aliases"]}
            for ledger_id in sorted(affected):
                service.audit(c, ledger_id, target["id"], "account.merge.offline", {
                    "retained_id": target["id"], "merged_ids": [item["id"] for item in sources],
                })
        return {"dry_run": False, "groups": mappings, "backup": backup}


def _archive_report(c, username, account_ids):
    if not account_ids or len(set(account_ids)) != len(account_ids):
        raise ValueError("请提供不重复的共享账户 ID")
    items = _inventory(c, username)
    report = []
    for account_id in account_ids:
        item = items.get(account_id)
        if item is None or item["merged_into_id"] is not None:
            raise ValueError("只能停用指定用户名下存在且未并入其他账户的共享账户 ID")
        counts = dict(c.execute("""
            SELECT kind,COUNT(*) FROM transactions
            WHERE source_account_id IN (SELECT account_id FROM account_links WHERE shared_account_id=?)
               OR destination_account_id IN (SELECT account_id FROM account_links WHERE shared_account_id=?)
            GROUP BY kind
        """, (account_id, account_id)))
        recurring_bills = c.execute("""
            SELECT COUNT(*) FROM recurring_bills AS b JOIN account_links AS l ON l.account_id=b.account_id
            WHERE l.shared_account_id=?
        """, (account_id,)).fetchone()[0]
        report.append({
            **item, "transactions": sum(counts.values()), "transactions_by_kind": counts,
            "recurring_bills": recurring_bills,
        })
    return report


def archive(path, username, account_ids, *, dry_run=False, destination=None):
    if dry_run:
        with db.reading(path) as c:
            return {"dry_run": True, "accounts": _archive_report(c, username, account_ids), "backup": None}
    with db.transaction(path) as c:
        report = _archive_report(c, username, account_ids)
        pending = [item for item in report if item["archived_at"] is None]
        if not pending:
            return {"dry_run": False, "accounts": report, "backup": None}
        for item in pending:
            if item["recurring_bills"]:
                raise ValueError(f"账户 {item['id']} 仍被周期计划引用，请先更换扣款账户")
        if destination is None:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            destination = str(Path(path).resolve().parent / f"pre-account-archive-{stamp}-{uuid4().hex[:8]}.sqlite3")
        backup = db.backup(path, destination)
        archived_at = db.now()
        for item in pending:
            account_id = item["id"]
            c.execute("UPDATE shared_accounts SET archived_at=? WHERE id=?", (archived_at, account_id))
            item["archived_at"] = archived_at
            affected_ledgers = {item["origin_ledger_id"], *(ref["ledger_id"] for ref in item["aliases"])}
            for ledger_id in sorted(affected_ledgers):
                service.audit(c, ledger_id, account_id, "account.archive.offline", {
                    "archived_at": archived_at, "transactions": item["transactions"],
                    "transactions_by_kind": item["transactions_by_kind"],
                    "alias_ids": [ref["alias_id"] for ref in item["aliases"] if ref["ledger_id"] == ledger_id],
                })
        return {"dry_run": False, "accounts": report, "backup": backup}
