"""财务业务层：所有写操作由调用方提供的同一事务包围。"""
import hashlib
import json
import sqlite3
from uuid import uuid4

from .db import now, audit_actor
from .models import AccountIn, CategoryIn, DomainError, LedgerIn, TransactionIn, display, money


def identifier() -> str:
    return str(uuid4())


def audit(c, ledger_id, entity_id, action, detail):
    c.execute(
        "INSERT INTO audit_events(ledger_id,entity_id,action,detail,created_at,actor_user_id) VALUES(?,?,?,?,?,?)",
        (ledger_id, entity_id, action, json.dumps(detail, ensure_ascii=False, sort_keys=True), now(), audit_actor.get()),
    )


def ledger(c, ledger_id):
    result = c.execute("SELECT * FROM ledgers WHERE id=?", (ledger_id,)).fetchone()
    if result is None:
        raise DomainError("账本不存在", 404)
    return dict(result)


def create_ledger(c, data: LedgerIn, owner_user_id: str):
    result = {"id": identifier(), **data.model_dump(), "created_at": now(), "owner_user_id": owner_user_id}
    c.execute("INSERT INTO ledgers(id,name,currency,created_at,owner_user_id) VALUES(:id,:name,:currency,:created_at,:owner_user_id)", result)
    audit(c, result["id"], result["id"], "ledger.create", data.model_dump())
    return result


def scoped(c, table, ledger_id, entity_id):
    assert table in {"accounts", "categories", "transactions", "recurring_bills"}
    row = c.execute(f"SELECT * FROM {table} WHERE ledger_id=? AND id=?", (ledger_id, entity_id)).fetchone()
    if row is None:
        raise DomainError(f"{table} 引用不存在或不属于当前账本", 422)
    return dict(row)


def account_output(row):
    row = dict(row)
    row["opening_balance"] = display(row.pop("opening_cents"))
    return row


def transaction_output(row):
    row = dict(row)
    row["amount"] = display(row.pop("amount_cents"))
    row.pop("fingerprint", None)
    return row


def create_account(c, ledger_id, data: AccountIn):
    ledger(c, ledger_id)
    values = {**data.model_dump(exclude={"opening_balance"}), "opening_cents": money(data.opening_balance, signed=True, zero=True)}
    old = c.execute("SELECT * FROM accounts WHERE ledger_id=? AND external_key=?", (ledger_id, data.external_key)).fetchone()
    if old:
        if any(old[key] != value for key, value in values.items()):
            raise DomainError("账户外部键已存在且内容不同", 409)
        return account_output(old), False
    row = {"id": identifier(), "ledger_id": ledger_id, **values}
    c.execute("INSERT INTO accounts VALUES(:id,:ledger_id,:external_key,:name,:type,:opening_cents)", row)
    audit(c, ledger_id, row["id"], "account.create", data.model_dump())
    return account_output(row), True


def create_category(c, ledger_id, data: CategoryIn):
    ledger(c, ledger_id)
    values = data.model_dump(exclude_none=True)
    old = c.execute("SELECT * FROM categories WHERE ledger_id=? AND external_key=?", (ledger_id, data.external_key)).fetchone()
    if old:
        if any(old[key] != value for key, value in values.items()):
            raise DomainError("分类外部键已存在且内容不同", 409)
        return dict(old), False
    values.setdefault("icon", "tag")
    row = {"id": identifier(), "ledger_id": ledger_id, **values}
    c.execute(
        "INSERT INTO categories(id,ledger_id,external_key,name,kind,icon) "
        "VALUES(:id,:ledger_id,:external_key,:name,:kind,:icon)", row,
    )
    audit(c, ledger_id, row["id"], "category.create", values)
    return row, True


def update_category_icon(c, ledger_id, category_id, icon):
    category = scoped(c, "categories", ledger_id, category_id)
    if category["icon"] != icon:
        c.execute("UPDATE categories SET icon=? WHERE id=? AND ledger_id=?", (icon, category_id, ledger_id))
        audit(c, ledger_id, category_id, "category.icon", {"old": category["icon"], "new": icon})
    return {**category, "icon": icon}


def create_transaction(c, ledger_id, data: TransactionIn, *, imported_status="active", void_reason="", exact_state=False):
    ledger(c, ledger_id)
    values = data.model_dump(exclude={"amount"})
    values["amount_cents"] = money(data.amount)
    src, dst, cat, ref = data.source_account_id, data.destination_account_id, data.category_id, data.refund_of_id
    for account in (src, dst):
        if account:
            scoped(c, "accounts", ledger_id, account)
    if cat:
        category = scoped(c, "categories", ledger_id, cat)
    original = None
    if data.kind == "income":
        valid = dst and not src and cat and not ref
        if cat and category["kind"] != "income":
            raise DomainError("收入必须使用收入分类")
    elif data.kind == "expense":
        valid = src and not dst and cat and not ref
        if cat and category["kind"] != "expense":
            raise DomainError("支出必须使用支出分类")
    elif data.kind in {"transfer", "repayment"}:
        valid = src and dst and src != dst and not cat and not ref
        if data.kind == "repayment" and dst and scoped(c, "accounts", ledger_id, dst)["type"] != "credit":
            raise DomainError("还款的目标账户必须是信用卡")
    else:
        valid = dst and not src and ref
        if ref:
            original = scoped(c, "transactions", ledger_id, ref)
            if original["kind"] != "expense":
                raise DomainError("退款只能关联原始支出")
            if cat and cat != original["category_id"]:
                raise DomainError("退款分类必须与原支出相同")
            values["category_id"] = original["category_id"]
            if data.date < original["date"]:
                raise DomainError("退款发生日不可早于原支出")
    if not valid:
        raise DomainError("交易账户/分类/原支出字段与类型不匹配；转出转入账户必须不同")
    digest = hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    old = c.execute("SELECT * FROM transactions WHERE ledger_id=? AND external_key=?", (ledger_id, data.external_key)).fetchone()
    if old:
        if old["fingerprint"] != digest:
            raise DomainError("交易幂等键已存在且内容不同", 409)
        if exact_state and (old["status"] != imported_status or old["void_reason"] != void_reason):
            raise DomainError("交易幂等键相同但作废状态/原因不同", 409)
        return transaction_output(old), False
    if original and values["amount_cents"] > original["amount_cents"]:
        raise DomainError("退款金额不可超过原支出金额", 409)
    if original and imported_status == "active":
        if original["status"] != "active":
            raise DomainError("有效退款不能关联已作废支出")
        refunded = sum(row[0] for row in c.execute(
            "SELECT amount_cents FROM transactions WHERE ledger_id=? AND refund_of_id=? AND status='active'",
            (ledger_id, ref),
        ))
        if refunded + values["amount_cents"] > original["amount_cents"]:
            raise DomainError("累计有效退款不可超过原支出金额", 409)
    row = {"id": identifier(), "ledger_id": ledger_id, **values, "status": imported_status,
           "void_reason": void_reason, "fingerprint": digest, "created_at": now(),
           "voided_at": now() if imported_status == "void" else None}
    c.execute("""INSERT INTO transactions
      (id,ledger_id,external_key,kind,date,amount_cents,source_account_id,destination_account_id,
       category_id,refund_of_id,memo,status,void_reason,fingerprint,created_at,voided_at)
      VALUES(:id,:ledger_id,:external_key,:kind,:date,:amount_cents,:source_account_id,:destination_account_id,
       :category_id,:refund_of_id,:memo,:status,:void_reason,:fingerprint,:created_at,:voided_at)""", row)
    audit(c, ledger_id, row["id"], "transaction.import" if exact_state else "transaction.create", transaction_output(row))
    return transaction_output(row), True


def void_transaction(c, ledger_id, transaction_id, reason):
    ledger(c, ledger_id)
    row = scoped(c, "transactions", ledger_id, transaction_id)
    if row["status"] == "void":
        if reason != row["void_reason"]:
            raise DomainError("流水已作废，不能修改原作废原因", 409)
        return transaction_output(row)
    if c.execute("SELECT 1 FROM transactions WHERE ledger_id=? AND refund_of_id=? AND status='active' LIMIT 1", (ledger_id, transaction_id)).fetchone():
        raise DomainError("原支出尚有有效退款，请先作废退款", 409)
    c.execute("UPDATE transactions SET status='void',void_reason=?,voided_at=? WHERE id=?", (reason, now(), transaction_id))
    audit(c, ledger_id, transaction_id, "transaction.void", {"reason": reason})
    return transaction_output(scoped(c, "transactions", ledger_id, transaction_id))


def list_transactions(c, ledger_id, *, start_date=None, end_date=None, kind=None, account_id=None,
                      category_id=None, status="active", limit=50, offset=0, sort="oldest"):
    ledger(c, ledger_id)
    conditions, args = ["ledger_id=?"], [ledger_id]
    for column, value, operator in [("date", start_date, ">="), ("date", end_date, "<="), ("kind", kind, "="), ("category_id", category_id, "=")]:
        if value is not None:
            conditions.append(f"{column}{operator}?")
            args.append(value)
    if status != "all":
        conditions.append("status=?")
        args.append(status)
    if account_id:
        scoped(c, "accounts", ledger_id, account_id)
        conditions.append("(source_account_id=? OR destination_account_id=?)")
        args.extend([account_id, account_id])
    if category_id:
        scoped(c, "categories", ledger_id, category_id)
    where = " AND ".join(conditions)
    total = c.execute(f"SELECT COUNT(*) FROM transactions WHERE {where}", args).fetchone()[0]
    ordering = "date DESC, id DESC" if sort == "newest" else "date, id"
    rows = c.execute(f"SELECT * FROM transactions WHERE {where} ORDER BY {ordering} LIMIT ? OFFSET ?", [*args, limit, offset])
    return {"total": total, "limit": limit, "offset": offset, "items": [transaction_output(row) for row in rows]}


def balances(c, ledger_id, as_of=None):
    ledger(c, ledger_id)
    accounts = [dict(row) for row in c.execute("SELECT * FROM accounts WHERE ledger_id=? ORDER BY external_key", (ledger_id,))]
    amounts = {a["id"]: a["opening_cents"] for a in accounts}
    sql, args = "SELECT * FROM transactions WHERE ledger_id=? AND status='active'", [ledger_id]
    if as_of:
        sql += " AND date<=?"
        args.append(as_of)
    for row in c.execute(sql, args):
        if row["source_account_id"]:
            amounts[row["source_account_id"]] -= row["amount_cents"]
        if row["destination_account_id"]:
            amounts[row["destination_account_id"]] += row["amount_cents"]
    return {"as_of": as_of, "net_balance": display(sum(amounts.values())), "items": [
        {**account_output(a), "balance": display(amounts[a["id"]])} for a in accounts]}


def statistics(c, ledger_id, start_date=None, end_date=None):
    book = ledger(c, ledger_id)
    return _statistics(c, [book], start_date, end_date)


def select_books(allowed, ledger_ids):
    if ledger_ids is None:
        return allowed
    requested = set(ledger_ids)
    books = [book for book in allowed if book["id"] in requested]
    if len(books) != len(requested):
        raise DomainError("账本不存在或无权访问", 404)
    return books


def _books_by_currency(books):
    by_currency = {}
    for book in books:
        by_currency.setdefault(book["currency"], []).append(book)
    return [group for _, group in sorted(by_currency.items())]


def combined_statistics(c, user_id, ledger_ids, start_date=None, end_date=None):
    owned = c.execute(
        "SELECT id,currency FROM ledgers WHERE owner_user_id=? ORDER BY id", (user_id,)
    ).fetchall()
    books = select_books(owned, ledger_ids)
    return {"ledger_count": len(books), "groups": [
        {"ledger_count": len(group), **_statistics(c, group, start_date, end_date, merge_categories=True)}
        for group in _books_by_currency(books)
    ]}


def _report_query(books, start_date, end_date, category_name=None, *, spending_only=False):
    kinds = "'expense', 'refund'" if spending_only else "'income', 'expense', 'refund'"
    source = f"""
        FROM transactions AS t
        JOIN categories AS c ON c.id=t.category_id AND c.ledger_id=t.ledger_id
        WHERE t.ledger_id IN (SELECT value FROM json_each(?))
          AND t.status='active' AND t.kind IN ({kinds})
    """
    args = [json.dumps([book["id"] for book in books])]
    for condition, value in (("t.date>=?", start_date), ("t.date<=?", end_date), ("c.name=?", category_name)):
        if value is not None:
            source += f" AND {condition}"
            args.append(value)
    return source, args


def spending_entries(c, books, start_date, end_date, category_name, limit, offset):
    source, args = _report_query(books, start_date, end_date, category_name, spending_only=True)
    total = c.execute("SELECT COUNT(*) " + source, args).fetchone()[0]
    currencies = {book["id"]: book["currency"] for book in books}
    rows = c.execute("""
        SELECT t.id,t.ledger_id,t.kind,t.date,t.amount_cents,t.refund_of_id,
               c.id AS category_id,c.name AS category_name
    """ + source + " ORDER BY t.date DESC,t.ledger_id,t.id LIMIT ? OFFSET ?", [*args, limit, offset])
    items = []
    for row in rows:
        item = dict(row)
        item["amount"] = display(item.pop("amount_cents"))
        item["currency"] = currencies[item["ledger_id"]]
        items.append(item)
    next_offset = offset + len(items) if offset + len(items) < total else None
    return {"total": total, "items": items, "limit": limit, "offset": offset, "next_offset": next_offset}


def spending_summary(c, books, start_date, end_date, category_name):
    def expense_fields(row):
        return {key: row[key] for key in ("gross_expense", "refunds", "net_expense")}

    groups = []
    for group in _books_by_currency(books):
        summary = _statistics(c, group, start_date, end_date, merge_categories=True,
                              spending_only=True, category_name=category_name)
        groups.append({
            "currency": summary["currency"],
            "ledger_ids": [book["id"] for book in group],
            "total": expense_fields(summary["total"]),
            "months": [{"month": row["month"], **expense_fields(row)} for row in summary["months"]],
            "categories": [{"name": row["name"], **expense_fields(row)} for row in summary["categories"]],
        })
    return groups


def _statistics(c, books, start_date, end_date, *, merge_categories=False, spending_only=False, category_name=None):
    source, args = _report_query(books, start_date, end_date, category_name, spending_only=spending_only)
    sql = """
        SELECT t.kind, t.amount_cents, t.date, c.id AS category_id,
               c.name AS category_name, c.kind AS category_kind, c.external_key, c.icon
    """ + source + " ORDER BY t.ledger_id"

    metrics = {"income": "income", "expense": "gross_expense", "refund": "refunds"}

    def empty():
        return {"income": 0, "gross_expense": 0, "refunds": 0}

    def output(group):
        net_expense = group["gross_expense"] - group["refunds"]
        return {
            **{key: display(value) for key, value in group.items()},
            "net_expense": display(net_expense),
            "net_income": display(group["income"] - net_expense),
        }

    total, months, categories, category_info, category_icons = empty(), {}, {}, {}, {}
    for row in c.execute(sql, args):
        key = row["category_id"]
        if merge_categories:
            key = (row["category_kind"], row["category_name"])
        if key not in category_info:
            category_info[key] = row
        if key not in categories:
            categories[key] = empty()
        category_icons.setdefault(key, set()).add(row["icon"])
        month = row["date"][:7]
        if month not in months:
            months[month] = empty()
        metric = metrics[row["kind"]]
        for group in (total, months[month], categories[key]):
            group[metric] += row["amount_cents"]

    keys = sorted(categories) if merge_categories else sorted(
        categories, key=lambda key: category_info[key]["external_key"]
    )
    return {
        "currency": books[0]["currency"],
        "start_date": start_date,
        "end_date": end_date,
        "total": output(total),
        "months": [{"month": month, **output(months[month])} for month in sorted(months)],
        "categories": [
            {
                "category_id": category_info[key]["category_id"],
                "name": category_info[key]["category_name"],
                "kind": category_info[key]["category_kind"],
                "icon": next(iter(category_icons[key])) if len(category_icons[key]) == 1 else "tag",
                **output(categories[key]),
            }
            for key in keys
        ],
    }
