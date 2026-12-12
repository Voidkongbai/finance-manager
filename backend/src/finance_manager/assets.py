"""Personal inventory and valuation history, independent of ledger transactions."""
import json
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction

from . import db
from .models import DomainError, display, money

SHANGHAI = timezone(timedelta(hours=8))

DEFAULT_CATEGORIES = (
    ("digital", "数码", "technology"),
    ("clothing", "服饰", "clothing"),
    ("book", "书籍", "learning"),
    ("daily", "日用", "household"),
    ("kitchen", "厨具", "food"),
    ("sport", "运动", "fitness"),
    ("other", "其他", "tag"),
)
FALLBACK = "other"


def today():
    return datetime.now(SHANGHAI).date().isoformat()


def delta_days(start, end):
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


def rounded(value):
    magnitude = abs(value)
    cents = (2 * magnitude.numerator + magnitude.denominator) // (2 * magnitude.denominator)
    return display(-cents if value < 0 else cents)


def audit(c, owner, entity_type, entity_id, action, detail):
    c.execute(
        """INSERT INTO asset_audit_events(owner_id,entity_type,entity_id,action,detail,created_at)
           VALUES(?,?,?,?,?,?)""",
        (owner, entity_type, entity_id, action, json.dumps(detail, ensure_ascii=False), db.now()),
    )


def list_categories(c, owner):
    rows = c.execute(
        """SELECT id,name,icon FROM asset_categories WHERE owner_id=?
           ORDER BY id='other',rowid""", (owner,),
    ).fetchall()
    return [dict(row) for row in rows] or [
        dict(id=key, name=name, icon=icon) for key, name, icon in DEFAULT_CATEGORIES
    ]


def seed_categories(c, owner):
    if not c.execute("SELECT 1 FROM asset_categories WHERE owner_id=? LIMIT 1", (owner,)).fetchone():
        c.executemany(
            "INSERT INTO asset_categories(owner_id,id,name,icon) VALUES(?,?,?,?)",
            [(owner, *entry) for entry in DEFAULT_CATEGORIES],
        )


def category(c, owner, key):
    return c.execute(
        "SELECT id,name,icon FROM asset_categories WHERE owner_id=? AND id=?", (owner, key)
    ).fetchone()


def add_category(c, owner, data):
    seed_categories(c, owner)
    values = data.model_dump()
    old = category(c, owner, data.id)
    if old:
        if dict(old) == values:
            return values
        raise DomainError("分类标识已存在，请刷新后再试", 409)
    check_category_name(c, owner, data.name, data.id)
    insert_category(c, owner, data)
    return values


def insert_category(c, owner, data):
    c.execute(
        "INSERT INTO asset_categories(owner_id,id,name,icon) VALUES(?,?,?,?)",
        (owner, data.id, data.name, data.icon),
    )
    audit(c, owner, "category", data.id, "create", data.model_dump())


def check_category_name(c, owner, name, key):
    if c.execute(
        "SELECT 1 FROM asset_categories WHERE owner_id=? AND name=? AND id<>?", (owner, name, key)
    ).fetchone():
        raise DomainError("已有同名实物分类", 409)


def update_category(c, owner, key, data):
    seed_categories(c, owner)
    old = category(c, owner, key)
    if not old:
        raise DomainError("实物分类不存在", 404)
    check_category_name(c, owner, data.name, key)
    values = {"id": key, **data.model_dump()}
    if dict(old) != values:
        c.execute("UPDATE asset_categories SET name=?,icon=? WHERE owner_id=? AND id=?",
                  (data.name, data.icon, owner, key))
        audit(c, owner, "category", key, "update", {"before": dict(old), "after": values})
    return values


def remove_category(c, owner, key):
    seed_categories(c, owner)
    old = category(c, owner, key)
    if not old:
        return
    if key == FALLBACK:
        raise DomainError("兜底分类不可删除")
    affected = c.execute(
        "SELECT id FROM physical_assets WHERE owner_id=? AND category_id=?", (owner, key)
    ).fetchall()
    c.execute(
        """UPDATE physical_assets SET category_id=?,revision=revision+1,updated_at=?
           WHERE owner_id=? AND category_id=?""", (FALLBACK, db.now(), owner, key)
    )
    for row in affected:
        audit(c, owner, "item", row["id"], "category_changed", {"before": key, "after": FALLBACK})
    c.execute("DELETE FROM asset_categories WHERE owner_id=? AND id=?", (owner, key))
    audit(c, owner, "category", key, "delete", dict(old))


def find_item(c, owner, key):
    return c.execute(
        "SELECT * FROM physical_assets WHERE owner_id=? AND id=?", (owner, key)
    ).fetchone()


def item(c, owner, key):
    row = find_item(c, owner, key)
    if row is None:
        raise DomainError("物件不存在", 404)
    return row


def fields(data, purchase_date):
    return [
        data.name, data.category_id, data.location, data.emoji,
        money(data.unit_price, zero=True), data.quantity, purchase_date,
        json.dumps(data.tags, ensure_ascii=False), data.note,
    ]


def saved_fields(row):
    return [row[key] for key in (
        "name", "category_id", "location", "emoji", "unit_cents", "quantity",
        "purchase_date", "tags", "note",
    )]


def check_dates(purchase_date, end, current_day):
    if purchase_date > current_day:
        raise DomainError("购入日期不能晚于今天")
    if end and end < purchase_date:
        raise DomainError("归档或处置日期不能早于购入日期")


def insert_item(c, owner, data, purchase_date, *, created, updated, status="holding", end=None):
    c.execute(
        """INSERT INTO physical_assets(owner_id,id,name,category_id,location,emoji,unit_cents,
           quantity,purchase_date,tags,note,status,status_date,created_at,updated_at,revision)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)""",
        (owner, data.id, *fields(data, purchase_date), status, end, created, updated),
    )


def create_item(c, owner, data, day):
    seed_categories(c, owner)
    old = find_item(c, owner, data.id)
    if old:
        if fields(data, data.purchase_date or old["purchase_date"]) == saved_fields(old):
            return old
        raise DomainError("物件标识已存在，请刷新后再试", 409)
    if not category(c, owner, data.category_id):
        raise DomainError("实物分类不存在")
    purchase_date = data.purchase_date or day
    check_dates(purchase_date, None, day)
    stamp = db.now()
    insert_item(c, owner, data, purchase_date, created=stamp, updated=stamp)
    audit(c, owner, "item", data.id, "create", data.model_dump() | {"purchase_date": purchase_date})
    return item(c, owner, data.id)


def check_revision(row, revision):
    if row["revision"] != revision:
        raise DomainError("物件已更新，请关闭详情并刷新后重试", 409)


def update_item(c, owner, key, data, day):
    old = item(c, owner, key)
    purchase_date = data.purchase_date or old["purchase_date"]
    values = fields(data, purchase_date)
    if values == saved_fields(old):
        return old
    check_revision(old, data.revision)
    if not category(c, owner, data.category_id):
        raise DomainError("实物分类不存在")
    check_dates(purchase_date, old["status_date"], day)
    if c.execute(
        "SELECT 1 FROM asset_valuations WHERE owner_id=? AND asset_id=? AND date<? LIMIT 1",
        (owner, key, purchase_date),
    ).fetchone():
        raise DomainError("购入日期不能晚于已有估值日期")
    c.execute(
        """UPDATE physical_assets SET name=?,category_id=?,location=?,emoji=?,unit_cents=?,
           quantity=?,purchase_date=?,tags=?,note=?,updated_at=?,revision=revision+1
           WHERE owner_id=? AND id=?""", (*values, db.now(), owner, key),
    )
    audit(c, owner, "item", key, "update", {
        "before": item_fields(old),
        "after": data.model_dump(exclude={"revision"}) | {"purchase_date": purchase_date},
    })
    return item(c, owner, key)


def change_status(c, owner, key, data, day):
    old = item(c, owner, key)
    if old["status"] == data.status:
        return old
    check_revision(old, data.revision)
    end = None if data.status == "holding" else old["status_date"] or day
    if end and end < old["purchase_date"]:
        raise DomainError("持有截止日期不能早于购入日期")
    c.execute(
        """UPDATE physical_assets SET status=?,status_date=?,revision=revision+1,updated_at=?
           WHERE owner_id=? AND id=?""", (data.status, end, db.now(), owner, key)
    )
    audit(c, owner, "item", key, "status", {
        "before": old["status"], "after": data.status, "date": day, "status_date": end,
    })
    return item(c, owner, key)


def valuation_view(row):
    return {"id": row["id"], "date": row["date"], "amount": display(row["amount_cents"]),
            "note": row["note"], "created_at": row["created_at"]}


def check_valuation(purchase_date, status_date, value_date, day):
    if not purchase_date <= value_date <= (status_date or day):
        raise DomainError("估值日期须在购入日期与持有截止日之间")


def insert_valuation(c, owner, key, data, stamp):
    c.execute(
        """INSERT INTO asset_valuations(owner_id,asset_id,id,date,amount_cents,note,created_at)
           VALUES(?,?,?,?,?,?,?)""",
        (owner, key, data.id, data.date, money(data.amount, zero=True), data.note, stamp),
    )


def add_valuation(c, owner, key, data, day):
    row = item(c, owner, key)
    existing = c.execute(
        "SELECT * FROM asset_valuations WHERE owner_id=? AND asset_id=? AND id=?",
        (owner, key, data.id),
    ).fetchone()
    if existing:
        if valuation_view(existing) == data.model_dump() | {"created_at": existing["created_at"]}:
            return row
        raise DomainError("估值标识已存在，请刷新后再试", 409)
    check_valuation(row["purchase_date"], row["status_date"], data.date, day)
    stamp = db.now()
    insert_valuation(c, owner, key, data, stamp)
    c.execute(
        """UPDATE physical_assets SET updated_at=?,revision=revision+1
           WHERE owner_id=? AND id=?""", (stamp, owner, key)
    )
    audit(c, owner, "item", key, "valuation", data.model_dump())
    return item(c, owner, key)


def item_fields(row):
    return {
        "name": row["name"], "category_id": row["category_id"], "location": row["location"],
        "emoji": row["emoji"], "unit_price": display(row["unit_cents"]), "quantity": row["quantity"],
        "purchase_date": row["purchase_date"], "tags": json.loads(row["tags"]), "note": row["note"],
    }


def item_view(row, latest, day):
    cost = row["unit_cents"] * row["quantity"]
    days = max(1, delta_days(row["purchase_date"], row["status_date"] or day))
    depreciation = None
    if latest is not None:
        loss = cost - latest["amount_cents"]
        elapsed = delta_days(row["purchase_date"], latest["date"])
        depreciation = {
            "amount": display(loss),
            "percent": rounded(Fraction(loss * 10_000, cost)) if cost else None,
            "days": elapsed,
            "daily_loss": rounded(Fraction(loss, elapsed)) if elapsed else None,
        }
    return {
        **item_fields(row),
        **{key: row[key] for key in ("id", "status", "status_date", "revision", "created_at", "updated_at")},
        "cost": display(cost), "holding_days": days, "daily_cost": rounded(Fraction(cost, days)),
        "latest_valuation": valuation_view(latest) if latest is not None else None,
        "depreciation": depreciation,
    }


def detail(c, owner, row, day):
    valuations = c.execute(
        """SELECT * FROM asset_valuations WHERE owner_id=? AND asset_id=?
           ORDER BY date DESC,created_at DESC,id DESC""", (owner, row["id"]),
    ).fetchall()
    history = c.execute(
        """SELECT id,action,detail,created_at FROM asset_audit_events
           WHERE owner_id=? AND entity_type='item' AND entity_id=? ORDER BY id DESC""",
        (owner, row["id"]),
    )
    return {
        **item_view(row, next(iter(valuations), None), day),
        "valuations": [valuation_view(value) for value in valuations],
        "history": [dict(event) | {"detail": json.loads(event["detail"])} for event in history],
    }


def totals(items):
    values = [money(row["latest_valuation"]["amount"], zero=True)
              for row in items if row["latest_valuation"] is not None]
    return {
        "records": len(items), "quantity": sum(row["quantity"] for row in items),
        "cost": display(sum(money(row["cost"], zero=True) for row in items)),
        "appraised_value": display(sum(values)) if values else None,
        "unappraised": len(items) - len(values),
    }


def inventory(c, owner, day):
    categories = list_categories(c, owner)
    rows = c.execute(
        """SELECT a.*, v.date AS value_date, v.amount_cents, v.note AS value_note,
                  v.created_at AS value_created_at, v.id AS value_id
           FROM physical_assets AS a LEFT JOIN asset_valuations AS v
           ON v.owner_id=a.owner_id AND v.asset_id=a.id AND v.id=(
               SELECT id FROM asset_valuations WHERE owner_id=a.owner_id AND asset_id=a.id
               ORDER BY date DESC,created_at DESC,id DESC LIMIT 1)
           WHERE a.owner_id=? ORDER BY a.updated_at DESC,a.id""", (owner,),
    )
    items, holding = [], []
    grouped = defaultdict(list)
    for row in rows:
        value = None
        if row["value_id"] is not None:
            value = {"id": row["value_id"], "date": row["value_date"], "amount_cents": row["amount_cents"],
                     "note": row["value_note"], "created_at": row["value_created_at"]}
        entry = item_view(row, value, day)
        items.append(entry)
        if entry["status"] == "holding":
            holding.append(entry)
            grouped[entry["category_id"]].append(entry)

    summary = totals(holding)
    cost = sum(money(row["cost"], zero=True) for row in holding)
    weighted_days = sum(row["holding_days"] * row["quantity"] for row in holding)
    daily = sum(Fraction(money(row["cost"], zero=True), row["holding_days"]) for row in holding)
    summary.update(
        daily_sum=rounded(daily),
        daily_weighted=rounded(Fraction(cost * summary["quantity"], weighted_days)) if weighted_days else "0.00",
        by_category=[
            {"category_id": cat["id"], **totals(grouped[cat["id"]])}
            for cat in categories if cat["id"] in grouped
        ],
    )
    return {"currency": "CNY", "as_of": day, "categories": categories, "items": items, "summary": summary}
