"""用户资金账户及账本引用。历史外键、外部键和幂等指纹继续使用账本引用。"""
from collections import defaultdict
from uuid import uuid4

from .db import now
from .models import DomainError, display, money


def output(row):
    row = dict(row)
    row["opening_balance"] = display(row.pop("opening_cents"))
    return row


def _catalog(c, ledger_id):
    return [dict(row) for row in c.execute("""
        SELECT s.*,origin.name AS origin_ledger_name,a.external_key AS origin_external_key
        FROM shared_accounts AS s
        JOIN ledgers AS origin ON origin.id=s.origin_ledger_id
        JOIN accounts AS a ON a.id=s.id
        JOIN ledgers AS book ON book.id=? AND book.currency=origin.currency
        WHERE s.merged_into_id IS NULL AND s.archived_at IS NULL
          AND (origin.id=book.id OR origin.owner_user_id=book.owner_user_id)
        ORDER BY s.name,s.id
    """, (ledger_id,))]


def _aliases(c, ledger_id):
    return [dict(row) for row in c.execute("""
        SELECT a.*,l.shared_account_id,s.archived_at FROM accounts AS a
        JOIN account_links AS l ON l.account_id=a.id
        JOIN shared_accounts AS s ON s.id=l.shared_account_id
        WHERE a.ledger_id=? ORDER BY a.external_key,a.id
    """, (ledger_id,))]


def list_for_ledger(c, ledger_id):
    aliases = defaultdict(list)
    for alias in _aliases(c, ledger_id):
        aliases[alias["shared_account_id"]].append(alias)
    result = []
    for account in _catalog(c, ledger_id):
        local = aliases[account["id"]]
        ref = local[0] if local else {"id": account["id"], "external_key": "shared-" + account["export_key"]}
        result.append(output({
            "id": ref["id"], "external_key": ref["external_key"], "ledger_id": ledger_id,
            "name": account["name"], "type": account["type"], "opening_cents": account["opening_cents"],
            "shared_account_id": account["id"], "alias_ids": [a["id"] for a in local],
            "origin_ledger_name": account["origin_ledger_name"], "origin_external_key": account["origin_external_key"],
        }))
    return result


def resolve(c, ledger_id, account_id):
    """解析共享 ID（含合并前的共享 ID）或当前账本的引用 ID。"""
    row = c.execute("""
        SELECT s.id,s.name,s.type,s.opening_cents,s.export_key,s.archived_at
        FROM shared_accounts AS s
        JOIN ledgers AS origin ON origin.id=s.origin_ledger_id
        JOIN ledgers AS book ON book.id=? AND book.currency=origin.currency
        WHERE (origin.id=book.id OR origin.owner_user_id=book.owner_user_id)
          AND s.id=COALESCE(
            (SELECT l.shared_account_id FROM account_links AS l
             JOIN accounts AS a ON a.id=l.account_id WHERE a.ledger_id=book.id AND a.id=?),
            (SELECT COALESCE(old.merged_into_id,old.id) FROM shared_accounts AS old
             JOIN ledgers AS old_book ON old_book.id=old.origin_ledger_id
             WHERE old.id=? AND old_book.currency=book.currency
               AND (old_book.id=book.id OR old_book.owner_user_id=book.owner_user_id)))
    """, (ledger_id, account_id, account_id)).fetchone()
    if row is None:
        raise DomainError("账户不存在或不属于当前用户与币种")
    return dict(row)


def _insert_alias(c, ledger_id, account, external_key, alias_id=None):
    row = {
        "id": alias_id or str(uuid4()), "ledger_id": ledger_id, "external_key": external_key,
        "shared_account_id": account["id"],
        **{key: account[key] for key in ("name", "type", "opening_cents")},
    }
    c.execute("INSERT INTO accounts VALUES(:id,:ledger_id,:external_key,:name,:type,:opening_cents)", row)
    c.execute("INSERT INTO account_links VALUES(:id,:shared_account_id)", row)
    return row


def bind(c, ledger_id, account_id, *, preferred=None, imported_archive_ids=frozenset()):
    account = resolve(c, ledger_id, account_id)
    alias = c.execute("""
        SELECT a.id FROM accounts AS a JOIN account_links AS l ON l.account_id=a.id
        WHERE a.ledger_id=? AND l.shared_account_id=?
        ORDER BY a.id=? DESC,a.id=? DESC,a.external_key LIMIT 1
    """, (ledger_id, account["id"], preferred, account_id)).fetchone()
    if account["archived_at"] and (
        not alias or (alias["id"] != preferred and alias["id"] not in imported_archive_ids)
    ):
        raise DomainError("账户已停用，不可用于新流水或周期账单")
    if alias:
        return alias["id"], account
    key = "shared-" + account["export_key"]
    while c.execute("SELECT 1 FROM accounts WHERE ledger_id=? AND external_key=?", (ledger_id, key)).fetchone():
        key = "shared-" + uuid4().hex
    return _insert_alias(c, ledger_id, account, key)["id"], account


def create(c, ledger_id, data, export_key=None, archive_status=None):
    values = {
        "name": data.name, "type": data.type,
        "opening_cents": money(data.opening_balance, signed=True, zero=True),
    }
    old = c.execute("""
        SELECT a.*,l.shared_account_id,s.archived_at FROM accounts AS a
        JOIN account_links AS l ON l.account_id=a.id
        JOIN shared_accounts AS s ON s.id=l.shared_account_id
        WHERE a.ledger_id=? AND a.external_key=?
    """, (ledger_id, data.external_key)).fetchone()
    shared = None
    if export_key:
        ids = c.execute("""
            SELECT DISTINCT COALESCE(s.merged_into_id,s.id) FROM shared_accounts AS s
            JOIN ledgers AS origin ON origin.id=s.origin_ledger_id
            JOIN ledgers AS book ON book.id=? AND book.currency=origin.currency
            WHERE s.export_key=? AND (origin.id=book.id OR origin.owner_user_id=book.owner_user_id)
        """, (ledger_id, export_key)).fetchall()
        if len(ids) > 1:
            raise DomainError("Excel 共享账户身份存在歧义", 409)
        if ids:
            shared = resolve(c, ledger_id, ids[0][0])
            if any(shared[key] != value for key, value in values.items()):
                raise DomainError("Excel 共享账户身份已存在且账户资料不同", 409)
    if old:
        if (any(old[key] != value for key, value in values.items())
                or (export_key and (not shared or old["shared_account_id"] != shared["id"]))
                or (archive_status == "archived" and not old["archived_at"])
                or (archive_status == "active" and old["archived_at"])):
            raise DomainError("账户外部键已存在且内容或共享账户身份不同", 409)
        old = dict(old)
        old.pop("archived_at")
        return output(old), False
    if shared:
        if bool(shared["archived_at"]) != (archive_status == "archived"):
            raise DomainError("Excel 共享账户的停用状态与已有账户不同", 409)
        return output(_insert_alias(c, ledger_id, shared, data.external_key)), True
    shared = {
        "id": str(uuid4()), "origin_ledger_id": ledger_id,
        "export_key": export_key or uuid4().hex, **values,
        "archived_at": now() if archive_status == "archived" else None,
    }
    c.execute("""
        INSERT INTO shared_accounts(id,origin_ledger_id,export_key,name,type,opening_cents,archived_at)
        VALUES(:id,:origin_ledger_id,:export_key,:name,:type,:opening_cents,:archived_at)
    """, shared)
    return output(_insert_alias(c, ledger_id, shared, data.external_key, shared["id"])), True


def export_aliases(c, ledger_id):
    return c.execute("""
        SELECT a.*,s.export_key,s.archived_at,s.id AS shared_account_id FROM accounts AS a
        JOIN account_links AS l ON l.account_id=a.id
        JOIN shared_accounts AS s ON s.id=l.shared_account_id
        WHERE a.ledger_id=? ORDER BY a.external_key
    """, (ledger_id,))


def archived_names(c, account_ids):
    if not account_ids:
        return {}
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='account_links'").fetchone():
        return {}
    slots = ",".join("?" for _ in account_ids)
    return dict(c.execute(f"""
        SELECT l.account_id,s.name FROM account_links AS l
        JOIN shared_accounts AS s ON s.id=l.shared_account_id
        WHERE s.archived_at IS NOT NULL AND l.account_id IN ({slots})
    """, sorted(account_ids)))


def _apply_movements(amounts, rows):
    for row in rows:
        if row["source"] in amounts:
            amounts[row["source"]] -= row["amount_cents"]
        if row["destination"] in amounts:
            amounts[row["destination"]] += row["amount_cents"]


def _movements(c, scope, scope_id, as_of):
    return c.execute("""
        SELECT src.shared_account_id AS source,dst.shared_account_id AS destination,t.amount_cents
        FROM ledgers AS book JOIN transactions AS t ON t.ledger_id=book.id
        LEFT JOIN account_links AS src ON src.account_id=t.source_account_id
        LEFT JOIN account_links AS dst ON dst.account_id=t.destination_account_id
        WHERE """ + scope + """ AND t.status='active' AND t.date<=?
    """, (scope_id, as_of or "9999-12-31"))


def ledger_balances(c, ledger_id, as_of):
    refs = {}
    for alias in _aliases(c, ledger_id):
        if not alias.pop("archived_at"):
            refs.setdefault(alias["shared_account_id"], alias)
    amounts = {key: a["opening_cents"] for key, a in refs.items()}
    _apply_movements(amounts, _movements(c, "book.id=?", ledger_id, as_of))
    return {"as_of": as_of, "net_balance": display(sum(amounts.values())), "items": [
        output({**a, "balance": display(amounts[key])}) for key, a in refs.items()
    ]}


def balance_groups(c, user_id, as_of):
    by_currency = defaultdict(list)
    for account in c.execute("""
        SELECT s.id,s.name,s.type,s.opening_cents,book.currency,
               book.name AS origin_ledger_name,a.external_key AS origin_external_key
        FROM shared_accounts AS s
        JOIN ledgers AS book ON book.id=s.origin_ledger_id
        JOIN accounts AS a ON a.id=s.id
        WHERE book.owner_user_id=? AND s.merged_into_id IS NULL AND s.archived_at IS NULL
        ORDER BY book.currency,s.name,s.id
    """, (user_id,)):
        by_currency[account["currency"]].append(dict(account))
    amounts = {a["id"]: a["opening_cents"] for rows in by_currency.values() for a in rows}
    _apply_movements(amounts, _movements(c, "book.owner_user_id=?", user_id, as_of))

    groups = []
    for currency, rows in by_currency.items():
        assets = sum(max(0, amounts[a["id"]]) for a in rows)
        liabilities = sum(max(0, -amounts[a["id"]]) for a in rows)
        groups.append({
            "currency": currency, "net_balance": display(assets - liabilities),
            "assets": display(assets), "liabilities": display(liabilities),
            "items": [output({**a, "balance": display(amounts[a["id"]])}) for a in rows],
        })
    return {"as_of": as_of, "groups": groups}
