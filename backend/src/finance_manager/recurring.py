"""周期账单规则、单月排期与经用户确认的实际流水。"""
from calendar import monthrange
from datetime import date
import re

from . import accounts, assets, service
from .models import DomainError, TransactionIn, display, iso_date, money


def month_date(value: str) -> date:
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", value):
        raise DomainError("月份须为 YYYY-MM")
    try:
        return date.fromisoformat(value + "-01")
    except ValueError as exc:
        raise DomainError("月份须为有效日期") from exc


def due_dates(bill, month: date) -> list[str]:
    first = date.fromisoformat(bill["first_due_date"])
    last_day = monthrange(month.year, month.month)[1]
    end = month.replace(day=last_day)
    if end < first:
        return []
    unit, count = bill["interval_unit"], bill["interval_count"]
    if unit in ("day", "week"):
        step = count * (7 if unit == "week" else 1)
        anchor = first.toordinal()
        offset = max(0, month.toordinal() - anchor)
        start = anchor + ((offset + step - 1) // step) * step
        return [date.fromordinal(day).isoformat() for day in range(start, end.toordinal() + 1, step)]
    month_offset = (month.year - first.year) * 12 + month.month - first.month
    if month_offset % (count * (12 if unit == "year" else 1)):
        return []
    return [month.replace(day=min(first.day, last_day)).isoformat()]


def output(row):
    result = dict(row)
    result["amount"] = display(result.pop("amount_cents"))
    result["active"] = bool(result["active"])
    return result


def check_category(connection, ledger_id, category_id):
    category = service.scoped(connection, "categories", ledger_id, category_id)
    if category["kind"] != "expense":
        raise DomainError("周期账单须选择支出分类")


def create(connection, ledger_id, data):
    fields = data.model_dump(exclude={"amount"})
    fields["amount_cents"] = money(data.amount)
    old = connection.execute(
        "SELECT * FROM recurring_bills WHERE ledger_id=? AND external_key=?",
        (ledger_id, data.external_key),
    ).fetchone()
    check_category(connection, ledger_id, data.category_id)
    fields["account_id"], _ = accounts.bind(connection, ledger_id, data.account_id,
                                             preferred=old["account_id"] if old else None)
    if old:
        if any(old[key] != value for key, value in fields.items()):
            raise DomainError("周期账单外部键已存在且内容不同", 409)
        return output(old), False
    bill = {"id": service.identifier(), "ledger_id": ledger_id, "active": 1, **fields}
    connection.execute(
        "INSERT INTO recurring_bills (id,ledger_id,external_key,name,first_due_date,amount_cents,account_id,"
        "category_id,interval_unit,interval_count) VALUES (:id,:ledger_id,:external_key,:name,:first_due_date,"
        ":amount_cents,:account_id,:category_id,:interval_unit,:interval_count)",
        bill,
    )
    service.audit(connection, ledger_id, bill["id"], "recurring.create", output(bill))
    return output(bill), True


def update(connection, ledger_id, bill_id, data):
    bill = service.scoped(connection, "recurring_bills", ledger_id, bill_id)
    check_category(connection, ledger_id, data.category_id)
    changes = data.model_dump(exclude={"amount"}, exclude_none=True)
    changes["account_id"], _ = accounts.bind(connection, ledger_id, data.account_id, preferred=bill["account_id"])
    changes["amount_cents"] = money(data.amount)
    interval_changed = any(
        key in changes and changes[key] != bill[key] for key in ("interval_unit", "interval_count")
    )
    if interval_changed and connection.execute(
        "SELECT 1 FROM recurring_entries WHERE ledger_id=? AND bill_id=? LIMIT 1",
        (ledger_id, bill_id),
    ).fetchone():
        raise DomainError("此计划已有入账历史，频率只能沿用原设置。请另建周期账单。", 409)
    updated = {**bill, **changes}
    if any(bill[key] != value for key, value in changes.items()):
        connection.execute(
            "UPDATE recurring_bills SET name=:name,amount_cents=:amount_cents,account_id=:account_id,"
            "category_id=:category_id,active=:active,interval_unit=:interval_unit,interval_count=:interval_count "
            "WHERE ledger_id=:ledger_id AND id=:id",
            updated,
        )
        service.audit(connection, ledger_id, bill_id, "recurring.update", data.model_dump(exclude_none=True))
    return output(updated)


def list_month(connection, ledger_id, month_key):
    month = month_date(month_key)
    end = month.replace(day=monthrange(month.year, month.month)[1])
    entries = connection.execute(
        """SELECT e.bill_id,e.due_date,t.id AS transaction_id,t.status,t.date,t.amount_cents
           FROM recurring_entries AS e
           JOIN transactions AS t ON t.ledger_id=e.ledger_id AND t.id=e.transaction_id
           WHERE e.ledger_id=? AND e.due_date BETWEEN ? AND ?""",
        (ledger_id, month.isoformat(), end.isoformat()),
    )
    booked = {}
    for entry in entries:
        booked.setdefault(entry["bill_id"], {})[entry["due_date"]] = entry
    rows = connection.execute(
        """SELECT b.*, EXISTS(SELECT 1 FROM recurring_entries AS e
                  WHERE e.ledger_id=b.ledger_id AND e.bill_id=b.id) AS frequency_locked
           FROM recurring_bills AS b WHERE b.ledger_id=? ORDER BY b.first_due_date,b.name,b.id""",
        (ledger_id,),
    )
    items = []
    for row in rows:
        bill = output(row)
        bill["frequency_locked"] = bool(bill["frequency_locked"])
        bill_entries = booked.get(bill["id"], {})
        dates = sorted(set(due_dates(bill, month)).union(bill_entries))
        if not dates:
            status = "not_started" if month_key < bill["first_due_date"][:7] else "not_due"
            items.append({**bill, "due_date": None, "status": status, "paid_date": None,
                          "paid_amount": None, "transaction_id": None})
        for due in dates:
            entry = bill_entries.get(due)
            if entry:
                status = "paid" if entry["status"] == "active" else "void"
            else:
                status = "pending" if bill["active"] else "paused"
            items.append({**bill, "due_date": due, "status": status,
                          "paid_date": entry["date"] if entry else None,
                          "paid_amount": display(entry["amount_cents"]) if entry else None,
                          "transaction_id": entry["transaction_id"] if entry else None})
    return {"month": month_key, "items": sorted(items, key=lambda item: item["due_date"] or "9999-99-99")}


def confirm(connection, ledger_id, bill_id, period, data):
    bill = service.scoped(connection, "recurring_bills", ledger_id, bill_id)
    if len(period) == 7:
        month = month_date(period)
        if bill["interval_unit"] != "month":
            raise DomainError("此账单须使用计划扣款日期 YYYY-MM-DD 确认")
        dates = due_dates(bill, month)
        if not dates:
            raise DomainError("该月没有计划扣款")
        scheduled = dates[0]
    else:
        try:
            scheduled = iso_date(period)
        except ValueError as exc:
            raise DomainError("请使用有效的计划扣款日期 YYYY-MM-DD") from exc
    month_key = scheduled[:7]
    previous = connection.execute(
        """SELECT t.* FROM recurring_entries AS e
           JOIN transactions AS t ON t.ledger_id=e.ledger_id AND t.id=e.transaction_id
           WHERE e.ledger_id=? AND e.bill_id=? AND e.due_date=?""",
        (ledger_id, bill_id, scheduled),
    ).fetchone()
    if not previous and scheduled not in due_dates(bill, month_date(month_key)):
        raise DomainError("该日期没有计划扣款")
    if previous and previous["status"] == "active":
        if previous["date"] != data.paid_date or previous["amount_cents"] != money(data.amount):
            raise DomainError("该期已入账，修改前请先作废原流水", 409)
        return service.transaction_outputs(connection, [previous])[0], False
    if not bill["active"]:
        raise DomainError("该账单已暂停，请先恢复", 409)
    if data.paid_date > assets.today():
        raise DomainError("实扣日期不能晚于今天")
    transaction, _ = service.create_transaction(connection, ledger_id, TransactionIn(
        external_key="recurring-" + service.identifier(),
        kind="expense",
        date=data.paid_date,
        amount=data.amount,
        source_account_id=bill["account_id"],
        category_id=bill["category_id"],
        memo=f"{bill['name']}（{scheduled} 周期账单）",
    ))
    connection.execute(
        """INSERT INTO recurring_entries (ledger_id,bill_id,due_date,transaction_id)
           VALUES (?,?,?,?) ON CONFLICT(ledger_id,bill_id,due_date)
           DO UPDATE SET transaction_id=excluded.transaction_id""",
        (ledger_id, bill_id, scheduled, transaction["id"]),
    )
    service.audit(connection, ledger_id, bill_id, "recurring.confirm", {
        "month": month_key, "due_date": scheduled, "transaction_id": transaction["id"],
    })
    return transaction, True
