"""Validate and merge portable asset snapshots in a single transaction."""
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from . import assets, db
from .asset_models import AssetCategory, AssetCreate, ValuationCreate
from .models import DomainError, iso_date

MAX_BYTES = 5 * 1024 * 1024
FORMAT = "finance-manager-assets"
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def legacy_time(value, fallback):
    if value is None or type(value) is int and value == 0:
        return fallback
    if type(value) is not int or value < 0:
        raise ValueError("备份时间须为毫秒时间戳")
    return (EPOCH + timedelta(milliseconds=value)).isoformat(timespec="microseconds")


def milliseconds(stamp):
    elapsed = datetime.fromisoformat(stamp) - EPOCH
    return elapsed // timedelta(milliseconds=1)


def price(value):
    if isinstance(value, str):
        return value
    if type(value) is int or isinstance(value, Decimal):
        # Avoid expanding exponents outside the supported money range.
        if 0 <= value < 10 ** 12:
            decimal = Decimal(value)
            if decimal == 0:
                return "0"
            if decimal.adjusted() >= -2 and decimal == round(decimal, 2):
                return format(round(decimal, 2), "f")
    raise ValueError("单价须为非负人民币金额，最多两位小数")


def object_list(value):
    if not isinstance(value, list) or any(not isinstance(entry, dict) for entry in value):
        raise ValueError("备份列表格式不正确")
    return value


def parse(content):
    if len(content) > MAX_BYTES:
        raise DomainError("备份文件超过 5 MiB", 413)
    try:
        # SQLite text must be well-formed UTF-8, including JSON escape sequences.
        payload = json.loads(content.decode("utf-8-sig"), parse_float=Decimal, parse_constant=reject_constant)
        json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        if not isinstance(payload, dict):
            raise ValueError("备份必须是 JSON 对象")
        version = payload.get("version", 1)
        if type(version) is not int or version not in {1, 2}:
            raise ValueError("备份版本不受支持")
        if payload.get("format") not in (None, FORMAT):
            raise ValueError("备份格式不受支持")
        return (
            payload.get("format") == FORMAT,
            object_list(payload.get("categories", [])),
            object_list(payload.get("items")),
        )
    except (ValueError, ArithmeticError, RecursionError) as exc:
        raise DomainError("实物资产备份格式无效，须包含 items 列表和可选的 categories 列表") from exc


def reject_constant(value):
    raise ValueError("JSON 不支持非有限数字")


def normalize_category(raw, native):
    icons = {key: icon for key, _, icon in assets.DEFAULT_CATEGORIES}
    return AssetCategory(id=raw.get("id"), name=raw.get("name"),
                         icon=raw.get("icon", "tag") if native else icons.get(raw.get("id"), "tag"))


def normalize_item(raw, categories, aliases, native, day, stamp):
    created = legacy_time(raw.get("createdAt") or raw.get("updatedAt"), stamp)
    updated = legacy_time(raw.get("updatedAt"), created)
    purchase = raw.get("purchaseDate")
    if purchase in ("", None):
        purchase = min(day, datetime.fromisoformat(created).astimezone(assets.SHANGHAI).date().isoformat())
    source = raw.get("category")
    category = aliases.get(source, source) if isinstance(source, str) else None
    data = AssetCreate(
        id=raw.get("id"), name=raw.get("name"),
        category_id=category if category in categories else assets.FALLBACK,
        emoji="" if raw.get("emoji") is None else raw.get("emoji"),
        location="" if raw.get("location") is None else raw.get("location"),
        unit_price=price(raw.get("price")),
        quantity=1 if raw.get("quantity") is None else raw.get("quantity"),
        purchase_date=purchase,
        tags=[] if raw.get("tags") is None else raw.get("tags"),
        note="" if raw.get("note") is None else raw.get("note"),
    )
    status = raw.get("status", "holding") if native else "holding"
    end = raw.get("statusDate") if native else None
    if status not in ("holding", "archived", "disposed"):
        raise ValueError("持有状态无效")
    if status == "holding" and end is not None or status != "holding" and (not isinstance(end, str) or iso_date(end) > day):
        raise ValueError("持有截止日期无效")
    assets.check_dates(purchase, end, day)
    valuations = []
    estimate_ids = set()
    if native:
        for raw_value in object_list(raw.get("valuations", [])):
            value = ValuationCreate.model_validate({k: v for k, v in raw_value.items() if k != "created_at"})
            if value.id in estimate_ids:
                raise ValueError("同一物件含重复的估值 ID")
            estimate_ids.add(value.id)
            assets.check_valuation(purchase, end, value.date, day)
            timestamp = datetime.fromisoformat(raw_value["created_at"])
            if timestamp.tzinfo is None:
                raise ValueError("估值创建时间须带时区")
            valuations.append((value, timestamp.astimezone(timezone.utc).isoformat(timespec="microseconds")))
    return data, status, end, created, updated, valuations


def merge_categories(c, owner, raw_categories, native):
    fresh = not c.execute("SELECT 1 FROM asset_categories WHERE owner_id=?", (owner,)).fetchone()
    if not (native and fresh):
        assets.seed_categories(c, owner)
    categories = normalize_categories(raw_categories, native)
    if fresh and native and assets.FALLBACK not in {entry.id for entry in categories}:
        key, name, icon = assets.DEFAULT_CATEGORIES[-1]
        categories.append(AssetCategory(id=key, name=name, icon=icon))
    if native and fresh:
        categories.sort(key=lambda entry: entry.id != assets.FALLBACK)
    aliases, added = {}, 0
    for data in categories:
        if assets.category(c, owner, data.id):
            continue
        same_name = c.execute("SELECT id FROM asset_categories WHERE owner_id=? AND name=?",
                              (owner, data.name)).fetchone()
        if same_name:
            aliases[data.id] = same_name["id"]
            continue
        assets.insert_category(c, owner, data)
        added += 1
    keys = {row["id"] for row in assets.list_categories(c, owner)}
    return keys, aliases, added


def normalize_categories(raw_categories, native):
    categories, seen = [], set()
    for index, raw in enumerate(raw_categories, 1):
        try:
            category = normalize_category(raw, native)
            if category.id in seen:
                raise ValueError("重复分类 ID")
            seen.add(category.id)
            categories.append(category)
        except (ValueError, TypeError) as exc:
            raise DomainError(f"备份第 {index} 个分类字段无效或 ID 重复") from exc
    return categories


def merge(c, owner, parsed, day):
    native, raw_categories, raw_items = parsed
    categories, aliases, added_categories = merge_categories(c, owner, raw_categories, native)
    added = skipped = skipped_images = 0
    seen = set()
    stamp = db.now()
    for index, raw in enumerate(raw_items, 1):
        try:
            data, status, end, created, updated, valuations = normalize_item(
                raw, categories, aliases, native, day, stamp
            )
            if data.id in seen:
                raise ValueError("重复物件 ID")
            seen.add(data.id)
        except DomainError as exc:
            raise DomainError(f"备份第 {index} 个物件：{exc.message}") from exc
        except (ValueError, ArithmeticError, TypeError, KeyError) as exc:
            raise DomainError(f"备份第 {index} 个物件字段无效或 ID 重复") from exc
        if assets.find_item(c, owner, data.id):
            skipped += 1
            continue
        assets.insert_item(c, owner, data, data.purchase_date, created=created, updated=updated, status=status, end=end)
        for value, created_at in valuations:
            assets.insert_valuation(c, owner, data.id, value, created_at)
        assets.audit(c, owner, "item", data.id, "import", {
            **data.model_dump(), "status": status, "status_date": end, "valuations": len(valuations),
        })
        added += 1
        if any(raw.get(key) for key in ("images", "imageAssetId", "imageFileID", "imagePath", "imageUrl")):
            skipped_images += 1
    return {"added_items": added, "skipped_items": skipped, "added_categories": added_categories,
            "skipped_images": skipped_images}


def export(c, owner):
    values = {}
    for row in c.execute(
        """SELECT * FROM asset_valuations WHERE owner_id=?
           ORDER BY asset_id,date DESC,created_at DESC,id DESC""", (owner,),
    ):
        values.setdefault(row["asset_id"], []).append(assets.valuation_view(row))
    items = []
    for row in c.execute("SELECT * FROM physical_assets WHERE owner_id=? ORDER BY created_at,id", (owner,)):
        items.append({
            "id": row["id"], "name": row["name"], "category": row["category_id"],
            "price": float(Decimal(row["unit_cents"]).scaleb(-2)), "quantity": row["quantity"],
            "purchaseDate": row["purchase_date"], "location": row["location"], "emoji": row["emoji"],
            "tags": json.loads(row["tags"]), "note": row["note"], "createdAt": milliseconds(row["created_at"]),
            "updatedAt": milliseconds(row["updated_at"]), "status": row["status"],
            "statusDate": row["status_date"], "valuations": values.get(row["id"], []),
        })
    return {"app": "账与本", "format": FORMAT, "version": 1, "exportedAt": milliseconds(db.now()),
            "categories": assets.list_categories(c, owner), "items": items}
