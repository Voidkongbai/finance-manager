"""月度账单规则与经用户确认的实际流水。"""
from calendar import monthrange
from datetime import date
import re

from . import service
from .models import DomainError, TransactionIn, display, money


def month_date(value: str) -> date:
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", value):
        raise DomainError("月份须为 YYYY-MM")
    try:
        return date.fromisoformat(value + "-01")
    except ValueError as exc:
        raise DomainError("月份须为有效日期") from exc


def due_date(first: str, month: date) -> str | None:
    if month.isoformat()[:7] < first[:7]:
        return None
    day = min(int(first[-2:]), monthrange(month.year, month.month)[1])
    return month.replace(day=day).isoformat()


def output(row):
    result = dict(row)
    result["amount"] = display(result.pop("amount_cents"))
    result["active"] = bool(result["active"])
    return result


def check_references(connection, ledger_id, account_id, category_id):
    service.scoped(connection, "accounts", ledger_id, account_id)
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
    if old:
        if any(old[key] != value for key, value in fields.items()):
            raise DomainError("周期账单外部键已存在且内容不同", 409)
        return output(old), False
    check_references(connection, ledger_id, data.account_id, data.category_id)
    bill = {"id": service.identifier(), "ledger_id": ledger_id, "active": 1, **fields}
    connection.execute(
        "INSERT INTO recurring_bills (id,ledger_id,external_key,name,first_due_date,amount_cents,account_id,category_id) "
        "VALUES (:id,:ledger_id,:external_key,:name,:first_due_date,:amount_cents,:account_id,:category_id)",
        bill,
    )
    service.audit(connection, ledger_id, bill["id"], "recurring.create", output(bill))
    return output(bill), True


def update(connection, ledger_id, bill_id, data):
    bill = service.scoped(connection, "recurring_bills", ledger_id, bill_id)
    check_references(connection, ledger_id, data.account_id, data.category_id)
    changes = data.model_dump(exclude={"amount"})
    changes["amount_cents"] = money(data.amount)
    if any(bill[key] != value for key, value in changes.items()):
        connection.execute(
            "UPDATE recurring_bills SET name=:name,amount_cents=:amount_cents,account_id=:account_id,"
            "category_id=:category_id,active=:active WHERE ledger_id=:ledger_id AND id=:id",
            {**changes, "ledger_id": ledger_id, "id": bill_id},
        )
        service.audit(connection, ledger_id, bill_id, "recurring.update", data.model_dump())
    return output({**bill, **changes})


def list_month(connection, ledger_id, month_key):
    month = month_date(month_key)
    rows = connection.execute(
        """SELECT b.*, e.due_date AS booked_due_date, t.id AS transaction_id,
                  t.status AS transaction_status, t.date AS paid_date, t.amount_cents AS paid_cents
           FROM recurring_bills AS b
           LEFT JOIN recurring_entries AS e
             ON e.ledger_id=b.ledger_id AND e.bill_id=b.id AND e.month=?
           LEFT JOIN transactions AS t ON t.ledger_id=b.ledger_id AND t.id=e.transaction_id
           WHERE b.ledger_id=? ORDER BY b.first_due_date,b.name,b.id""",
        (month_key, ledger_id),
    )
    bills = []
    for row in rows:
        bill = output(row)
        due = bill.pop("booked_due_date") or due_date(row["first_due_date"], month)
        transaction_status = bill.pop("transaction_status")
        paid_cents = bill.pop("paid_cents")
        status = (
            "paid" if transaction_status == "active"
            else "not_started" if due is None
            else "paused" if not bill["active"]
            else "void" if transaction_status == "void"
            else "pending"
        )
        bill.update(due_date=due, status=status, paid_amount=display(paid_cents) if paid_cents is not None else None)
        bills.append(bill)
    return {"month": month_key, "items": sorted(bills, key=lambda bill: bill["due_date"] or "9999-99-99")}


def confirm(connection, ledger_id, bill_id, month_key, data):
    month = month_date(month_key)
    bill = service.scoped(connection, "recurring_bills", ledger_id, bill_id)
    scheduled = due_date(bill["first_due_date"], month)
    if scheduled is None:
        raise DomainError("该期早于首期扣款月份")
    previous = connection.execute(
        """SELECT t.* FROM recurring_entries AS e
           JOIN transactions AS t ON t.ledger_id=e.ledger_id AND t.id=e.transaction_id
           WHERE e.ledger_id=? AND e.bill_id=? AND e.month=?""",
        (ledger_id, bill_id, month_key),
    ).fetchone()
    if previous and previous["status"] == "active":
        if previous["date"] != data.paid_date or previous["amount_cents"] != money(data.amount):
            raise DomainError("该期已入账，修改前请先作废原流水", 409)
        return service.transaction_output(previous), False
    if not bill["active"]:
        raise DomainError("该账单已暂停，请先恢复", 409)
    if data.paid_date > date.today().isoformat():
        raise DomainError("实扣日期不能晚于今天")
    transaction, _ = service.create_transaction(connection, ledger_id, TransactionIn(
        external_key="recurring-" + service.identifier(),
        kind="expense",
        date=data.paid_date,
        amount=data.amount,
        source_account_id=bill["account_id"],
        category_id=bill["category_id"],
        memo=f"{bill['name']}（{month_key} 周期账单）",
    ))
    connection.execute(
        """INSERT INTO recurring_entries (ledger_id,bill_id,month,due_date,transaction_id)
           VALUES (?,?,?,?,?) ON CONFLICT(bill_id,month)
           DO UPDATE SET transaction_id=excluded.transaction_id""",
        (ledger_id, bill_id, month_key, scheduled, transaction["id"]),
    )
    service.audit(connection, ledger_id, bill_id, "recurring.confirm", {
        "month": month_key, "due_date": scheduled, "transaction_id": transaction["id"],
    })
    return transaction, True
