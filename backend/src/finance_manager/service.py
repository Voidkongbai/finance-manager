"""财务业务层：所有写操作由调用方提供的同一事务包围。"""
import hashlib
import json
import sqlite3
from uuid import uuid4

from . import accounts
from .db import now, audit_actor
from .models import AccountIn, CategoryIn, DomainError, LedgerIn, TransactionIn, TransactionUpdate, display, money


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
    assert table in {"categories", "transactions", "recurring_bills"}
    row = c.execute(f"SELECT * FROM {table} WHERE ledger_id=? AND id=?", (ledger_id, entity_id)).fetchone()
    if row is None:
        raise DomainError(f"{table} 引用不存在或不属于当前账本", 422)
    return dict(row)


def transaction_output(row, archived_names=None):
    row = dict(row)
    row["amount"] = display(row.pop("amount_cents"))
    row.pop("fingerprint", None)
    if "original_kind" in row:
        row["refund_original_kind"] = row.pop("original_kind")
    if archived_names:
        for side in ("source", "destination"):
            name = archived_names.get(row[f"{side}_account_id"])
            if name is not None:
                row[f"{side}_account_archived_name"] = name
    return row


def _has_times_table(c) -> bool:
    return c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='transaction_times'"
    ).fetchone() is not None


def _transaction_times_map(c, tx_ids) -> dict[str, str]:
    ids = sorted({tid for tid in tx_ids if tid})
    if not ids or not _has_times_table(c):
        return {}
    return dict(c.execute(
        "SELECT transaction_id, occurred_time FROM transaction_times "
        "WHERE transaction_id IN (SELECT value FROM json_each(?))",
        (json.dumps(ids),),
    ).fetchall())


def _set_transaction_time(c, transaction_id: str, occurred_time: str | None) -> None:
    if not _has_times_table(c):
        return
    if occurred_time:
        c.execute(
            "INSERT INTO transaction_times(transaction_id,occurred_time) VALUES(?,?) "
            "ON CONFLICT(transaction_id) DO UPDATE SET occurred_time=excluded.occurred_time",
            (transaction_id, occurred_time),
        )
    else:
        c.execute("DELETE FROM transaction_times WHERE transaction_id=?", (transaction_id,))


def transaction_outputs(c, rows):
    rows = [dict(row) for row in rows]
    account_ids = {
        row[field] for row in rows for field in ("source_account_id", "destination_account_id") if row[field]
    }
    names = accounts.archived_names(c, account_ids)
    times = _transaction_times_map(c, (row["id"] for row in rows))
    for row in rows:
        row.setdefault("occurred_time", times.get(row["id"]))
    originals = {row["refund_of_id"] for row in rows if row["refund_of_id"]}
    if originals:
        kinds = dict(c.execute(
            "SELECT id,kind FROM transactions WHERE id IN (SELECT value FROM json_each(?))",
            (json.dumps(sorted(originals)),),
        ).fetchall())
        for row in rows:
            if row["refund_of_id"]:
                row["original_kind"] = kinds[row["refund_of_id"]]
    return [transaction_output(row, names) for row in rows]


def create_account(c, ledger_id, data: AccountIn, *, export_key=None, archive_status=None):
    ledger(c, ledger_id)
    row, created = accounts.create(c, ledger_id, data, export_key, archive_status)
    if created:
        audit(c, ledger_id, row["id"], "account.create", {
            **data.model_dump(), "shared_account_id": row["shared_account_id"],
            **({"archived": True} if archive_status == "archived" else {}),
        })
    return row, created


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


TRANSACTION_FIELDS = (
    "external_key", "kind", "date", "amount_cents", "source_account_id",
    "destination_account_id", "category_id", "refund_of_id", "memo",
)


def fingerprint(values):
    fields = {key: values[key] for key in TRANSACTION_FIELDS}
    occurred_time = values["occurred_time"] if "occurred_time" in values.keys() else None
    if occurred_time:
        fields["occurred_time"] = occurred_time
    return hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def transaction_values(c, ledger_id, values, old, imported_archive_ids=frozenset()):
    src, dst = values["source_account_id"], values["destination_account_id"]
    cat, ref = values["category_id"], values["refund_of_id"]
    kind = values["kind"]
    original = None
    if kind == "refund":
        if not ref:
            raise DomainError("退款必须关联原流水")
        original = scoped(c, "transactions", ledger_id, ref)
        if original["kind"] not in {"income", "expense"}:
            raise DomainError("退款只能关联原始收入或支出")
        valid = not (src if original["kind"] == "expense" else dst)
        values["category_id"] = cat or original["category_id"]
    elif kind in {"income", "expense"}:
        valid = cat and not ref and not (src if kind == "income" else dst)
        if cat and scoped(c, "categories", ledger_id, cat)["kind"] != kind:
            raise DomainError("收入必须使用收入分类" if kind == "income" else "支出必须使用支出分类")
    else:
        valid = src and dst and not cat and not ref
    if not valid:
        raise DomainError("交易账户、分类或原流水字段与类型不匹配")
    resolved = {}
    for field, account_id in (("source_account_id", src), ("destination_account_id", dst)):
        if account_id:
            values[field], resolved[field] = accounts.bind(
                c, ledger_id, account_id, preferred=old[field] if old else None,
                imported_archive_ids=imported_archive_ids,
            )
    if kind in {"transfer", "repayment"}:
        if resolved["source_account_id"]["id"] == resolved["destination_account_id"]["id"]:
            raise DomainError("转出转入账户必须不同")
        if kind == "repayment" and resolved["destination_account_id"]["type"] != "credit":
            raise DomainError("还款的目标账户必须是信用卡")
    return original


def refund_totals(c, ledger_id, original_id, exclude_id=""):
    # 逐行按整数分求和，避免 Excel 批量录入时 SQLite 整数聚合溢出。
    rows = c.execute(
        """SELECT date,amount_cents FROM transactions
           WHERE ledger_id=? AND refund_of_id=? AND status='active' AND id<>?""",
        (ledger_id, original_id, exclude_id),
    )
    total, earliest = 0, None
    for row in rows:
        total += row["amount_cents"]
        earliest = min(earliest, row["date"]) if earliest else row["date"]
    return total, earliest


def validate_refund(c, ledger_id, values, original, status, exclude_id=""):
    if values["category_id"] != original["category_id"]:
        raise DomainError("退款分类必须与原流水相同")
    if status == "active":
        if original["status"] != "active":
            raise DomainError("有效退款不能关联已作废支出" if original["kind"] == "expense" else "有效退款不能关联已作废收入")
        if values["date"] < original["date"]:
            raise DomainError("退款发生日不可早于原流水")
        refunded, _ = refund_totals(c, ledger_id, original["id"], exclude_id)
        if refunded + values["amount_cents"] > original["amount_cents"]:
            raise DomainError("累计有效退款不可超过原流水金额", 409)


def create_transaction(c, ledger_id, data: TransactionIn, *, imported_status="active", void_reason="",
                       exact_state=False, imported_archive_ids=frozenset()):
    ledger(c, ledger_id)
    values = data.model_dump(exclude={"amount"})
    values["amount_cents"] = money(data.amount)
    old = c.execute("SELECT * FROM transactions WHERE ledger_id=? AND external_key=?", (ledger_id, data.external_key)).fetchone()
    original = transaction_values(c, ledger_id, values, old, imported_archive_ids)
    digest = fingerprint(values)
    if old:
        old_dict = dict(old)
        old_dict["occurred_time"] = _transaction_times_map(c, [old["id"]]).get(old["id"])
        if exact_state:
            if fingerprint(old_dict) != digest:
                raise DomainError("交易外部键已存在且当前内容不同", 409)
            if old["status"] != imported_status or old["void_reason"] != void_reason:
                raise DomainError("交易幂等键相同但作废状态/原因不同", 409)
        elif old["fingerprint"] != digest and fingerprint(old_dict) != digest:
            if original and values["category_id"] != original["category_id"]:
                raise DomainError("退款分类必须与原流水相同")
            raise DomainError("交易幂等键已存在且内容不同", 409)
        return transaction_outputs(c, [old])[0], False
    if original:
        validate_refund(c, ledger_id, values, original, imported_status)
    row = {"id": identifier(), "ledger_id": ledger_id, **values, "status": imported_status,
           "void_reason": void_reason, "fingerprint": digest, "created_at": now(),
           "voided_at": now() if imported_status == "void" else None}
    c.execute("""INSERT INTO transactions
      (id,ledger_id,external_key,kind,date,amount_cents,source_account_id,destination_account_id,
       category_id,refund_of_id,memo,status,void_reason,fingerprint,created_at,voided_at)
      VALUES(:id,:ledger_id,:external_key,:kind,:date,:amount_cents,:source_account_id,:destination_account_id,
       :category_id,:refund_of_id,:memo,:status,:void_reason,:fingerprint,:created_at,:voided_at)""", row)
    if values.get("occurred_time"):
        _set_transaction_time(c, row["id"], values["occurred_time"])
    item = transaction_outputs(c, [row])[0]
    audit(c, ledger_id, row["id"], "transaction.import" if exact_state else "transaction.create", item)
    return item, True


def transaction_detail(c, ledger_id, row):
    row_dict = dict(row)
    if "occurred_time" not in row_dict:
        row_dict["occurred_time"] = _transaction_times_map(c, [row_dict["id"]]).get(row_dict["id"])
    item = transaction_outputs(c, [row_dict])[0]
    item["revision"] = fingerprint(row_dict)
    if row_dict["kind"] in {"income", "expense"}:
        refunded, _ = refund_totals(c, ledger_id, row_dict["id"])
        item["refunded_amount"] = display(refunded)
        item["refundable_amount"] = display(row_dict["amount_cents"] - refunded if row_dict["status"] == "active" else 0)
    return item


def update_transaction(c, ledger_id, transaction_id, data: TransactionUpdate):
    row = scoped(c, "transactions", ledger_id, transaction_id)
    if row["status"] != "active":
        raise DomainError("已作废流水只能查看", 409)
    row["occurred_time"] = _transaction_times_map(c, [transaction_id]).get(transaction_id)
    values = {
        **row, **data.model_dump(exclude={"revision", "amount"}),
        "amount_cents": money(data.amount),
    }
    original = transaction_values(c, ledger_id, values, row)
    previous = fingerprint(row)
    if fingerprint(values) == previous:
        return transaction_detail(c, ledger_id, row)
    if data.revision != previous:
        raise DomainError("流水已更新，请重新打开后编辑", 409)
    if original:
        validate_refund(c, ledger_id, values, original, row["status"], transaction_id)
    if row["kind"] in {"income", "expense"}:
        refunded, earliest = refund_totals(c, ledger_id, transaction_id)
        if values["amount_cents"] < refunded:
            raise DomainError("原流水金额不可低于累计有效退款", 409)
        if earliest and values["date"] > earliest:
            raise DomainError("原流水日期不可晚于最早的有效退款", 409)
    c.execute("""UPDATE transactions SET date=:date,amount_cents=:amount_cents,memo=:memo,
                 category_id=:category_id,source_account_id=:source_account_id,
                 destination_account_id=:destination_account_id WHERE id=:id""", values)
    _set_transaction_time(c, transaction_id, values.get("occurred_time"))
    audit(c, ledger_id, transaction_id, "transaction.update", {
        "before": transaction_output(row), "after": transaction_output(values),
    })
    if row["category_id"] != values["category_id"]:
        refunds = c.execute(
            "SELECT id FROM transactions WHERE ledger_id=? AND refund_of_id=?", (ledger_id, transaction_id),
        ).fetchall()
        c.execute("UPDATE transactions SET category_id=? WHERE ledger_id=? AND refund_of_id=?",
                  (values["category_id"], ledger_id, transaction_id))
        for refund in refunds:
            audit(c, ledger_id, refund["id"], "transaction.refund_category", {
                "refund_of_id": transaction_id, "old": row["category_id"], "new": values["category_id"],
            })
    return transaction_detail(c, ledger_id, values)


def void_transaction(c, ledger_id, transaction_id, reason):
    ledger(c, ledger_id)
    row = scoped(c, "transactions", ledger_id, transaction_id)
    if row["status"] == "void":
        if reason != row["void_reason"]:
            raise DomainError("流水已作废，不能修改原作废原因", 409)
        return transaction_outputs(c, [row])[0]
    if c.execute("SELECT 1 FROM transactions WHERE ledger_id=? AND refund_of_id=? AND status='active' LIMIT 1", (ledger_id, transaction_id)).fetchone():
        raise DomainError("原流水尚有有效退款，请先作废退款", 409)
    c.execute("UPDATE transactions SET status='void',void_reason=?,voided_at=? WHERE id=?", (reason, now(), transaction_id))
    audit(c, ledger_id, transaction_id, "transaction.void", {"reason": reason})
    return transaction_outputs(c, [scoped(c, "transactions", ledger_id, transaction_id)])[0]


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
        shared_id = accounts.resolve(c, ledger_id, account_id)["id"]
        conditions.append("""(source_account_id IN (SELECT account_id FROM account_links WHERE shared_account_id=?)
                           OR destination_account_id IN (SELECT account_id FROM account_links WHERE shared_account_id=?))""")
        args.extend([shared_id, shared_id])
    if category_id:
        scoped(c, "categories", ledger_id, category_id)
    where = " AND ".join(conditions)
    total = c.execute(f"SELECT COUNT(*) FROM transactions WHERE {where}", args).fetchone()[0]
    if _has_times_table(c):
        ordering = (
            "transactions.date DESC, COALESCE(tt.occurred_time, '') DESC, transactions.id DESC"
            if sort == "newest"
            else "transactions.date, COALESCE(tt.occurred_time, ''), transactions.id"
        )
        rows = c.execute(
            f"SELECT transactions.*, tt.occurred_time FROM transactions "
            f"LEFT JOIN transaction_times AS tt ON tt.transaction_id = transactions.id "
            f"WHERE {where} ORDER BY {ordering} LIMIT ? OFFSET ?",
            [*args, limit, offset],
        )
    else:
        ordering = "date DESC, id DESC" if sort == "newest" else "date, id"
        rows = c.execute(f"SELECT * FROM transactions WHERE {where} ORDER BY {ordering} LIMIT ? OFFSET ?", [*args, limit, offset])
    return {"total": total, "limit": limit, "offset": offset, "items": transaction_outputs(c, rows)}


def balances(c, ledger_id, as_of=None):
    ledger(c, ledger_id)
    return accounts.ledger_balances(c, ledger_id, as_of)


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
        LEFT JOIN transactions AS original ON original.id=t.refund_of_id AND original.ledger_id=t.ledger_id
        WHERE t.ledger_id IN (SELECT value FROM json_each(?))
          AND t.status='active' AND t.kind IN ({kinds})
    """
    if spending_only:
        source += " AND (t.kind='expense' OR original.kind='expense')"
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
               c.name AS category_name, c.kind AS category_kind, c.external_key, c.icon,
               original.kind AS original_kind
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
        amount = row["amount_cents"]
        if row["kind"] == "refund" and row["original_kind"] == "income":
            metric = "income"
            amount = -amount
        for group in (total, months[month], categories[key]):
            group[metric] += amount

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
