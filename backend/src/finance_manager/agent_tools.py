"""Agent 财务与联网领域 Tool 定义、服务端鉴权执行器与分级待确认动作机制。"""
from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import re
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from . import accounts, agent_crypto, agent_prompts, agent_web, assets, db, recurring, service
from .asset_models import AssetCreate, AssetStatus, AssetUpdate, ValuationCreate
from .models import (
    AccountIn, CategoryIconIn, CategoryIn, DomainError, LedgerIn, RecurringBillIn,
    RecurringBillUpdate, RecurringEntryIn, TransactionIn, TransactionUpdate,
    display, iso_date, money, safe_text,
)

KIND_LABELS = {
    "income": "收入",
    "expense": "支出",
    "transfer": "转账",
    "repayment": "还款",
    "refund": "退款",
}

ACCOUNT_TYPE_LABELS = {
    "cash": "现金",
    "bank": "银行/储蓄",
    "credit": "信用卡",
    "other": "其他账户",
}

INTERVAL_UNIT_LABELS = {
    "day": "天",
    "week": "周",
    "month": "月",
    "year": "年",
}

ASSET_STATUS_LABELS = {
    "active": "持有中",
    "sold": "已出闲置",
    "retired": "已退役",
}

FIELD_LABELS = {
    "name": "名称",
    "amount": "金额",
    "account_id": "账户",
    "category_id": "分类",
    "active": "启用状态",
    "interval_unit": "周期单位",
    "interval_count": "周期间隔",
    "unit_price": "单价",
    "quantity": "数量",
    "purchase_date": "购入日期",
    "location": "位置",
    "emoji": "图标",
    "tags": "标签",
    "note": "备注",
    "occurred_time": "时间",
}


def _format_patch_detail(key: str, value: Any) -> str:
    label = FIELD_LABELS.get(key, key)
    if key == "interval_unit":
        text = INTERVAL_UNIT_LABELS.get(str(value), str(value))
    elif key == "active":
        text = "启用" if value else "停用"
    elif isinstance(value, list):
        text = "、".join(str(v) for v in value) or "无"
    else:
        text = str(value) if value not in (None, "") else "空"
    return f"{label}：{text}"

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "load_skill",
            "description": "按需加载指定专业财务 Skill 的完整 SOP 和业务口径规程（例如 quick-bookkeeping、image-bookkeeping、shopping-advisor、balance-reconciliation、financial-analysis、batch-bill-import、recurring-steward、asset-valuation 或用户自定义 Skill）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_name": {"type": "string", "description": "Skill 名称"},
                },
                "required": ["skill_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_memory",
            "description": "读取、保存或删除用户的长期记账偏好与映射规则（跨 200k 上下文压缩永久保留）。例如商户默认分类、账户别名、预算偏好。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "save", "delete"]},
                    "category": {"type": "string", "enum": ["habit", "mapping", "budget", "note"], "description": "记忆类型"},
                    "content": {"type": "string", "description": "要保存的简洁偏好内容（action=save 时必填）"},
                    "memory_id": {"type": "string", "description": "要删除的记忆 ID（action=delete 时必填）"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_workspace_context",
            "description": "获取当前用户的全部账本、各账本收支分类、活跃资金账户字典，以及跨账本全局余额与各账本净额。记账、查账、错别字账户匹配和对账前应优先调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "as_of": {"type": "string", "description": "可选截止日期 YYYY-MM-DD，默认为截至最新"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_transactions",
            "description": "按条件检索指定账本的流水明细，支持日期范围、流水类型、账户、分类、备注关键字和金额区间过滤。",
            "parameters": {
                "type": "object",
                "properties": {
                    "ledger_id": {"type": "string", "description": "目标账本 ID"},
                    "start_date": {"type": "string", "description": "起始日期 YYYY-MM-DD"},
                    "end_date": {"type": "string", "description": "结束日期 YYYY-MM-DD"},
                    "kind": {"type": "string", "enum": ["income", "expense", "transfer", "repayment", "refund"]},
                    "account_id": {"type": "string", "description": "账户 ID 或共享账户 ID"},
                    "category_id": {"type": "string", "description": "分类 ID"},
                    "keyword": {"type": "string", "description": "备注/分类/账户模糊搜索关键词"},
                    "min_amount": {"type": "string", "description": "最小金额十进制字符串，如 100.00"},
                    "max_amount": {"type": "string", "description": "最大金额十进制字符串，如 500.00"},
                    "status": {"type": "string", "enum": ["active", "void", "all"], "default": "active"},
                    "sort": {"type": "string", "enum": ["newest", "oldest"], "default": "newest"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 30},
                },
                "required": ["ledger_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "analyze_finances",
            "description": "对单账本或跨账本合并执行精确整数分财务统计，返回总收支、净结余、储蓄率、分类占比排行、月度趋势，并可自动计算较上一周期的环比增减额与涨跌幅。",
            "parameters": {
                "type": "object",
                "properties": {
                    "scope": {"type": "string", "enum": ["ledger", "combined"], "default": "ledger"},
                    "ledger_id": {"type": "string", "description": "scope=ledger 时必填"},
                    "ledger_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "scope=combined 时可选，不传则统计全部账本",
                    },
                    "start_date": {"type": "string", "description": "起始日期 YYYY-MM-DD"},
                    "end_date": {"type": "string", "description": "结束日期 YYYY-MM-DD"},
                    "compare_previous_period": {
                        "type": "boolean",
                        "default": True,
                        "description": "当指定 start_date 与 end_date 时自动与上一同等周期做环比对比",
                    },
                },
                "required": ["scope"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_recurring_and_assets",
            "description": "查询周期账单排期（本月待扣/已扣/逾期提醒）以及个人实物资产清单、持有总值、加权日均成本与最新估值折旧。",
            "parameters": {
                "type": "object",
                "properties": {
                    "domain": {"type": "string", "enum": ["recurring", "assets", "both"], "default": "both"},
                    "ledger_id": {"type": "string", "description": "查询周期账单时必填的账本 ID"},
                    "month": {"type": "string", "description": "周期账单月份 YYYY-MM，默认本月"},
                },
                "required": ["domain"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "record_transactions",
            "description": "记录单笔或多笔流水（支持收入/支出/转账/还款/退款）。单笔常规记账在智能模式下可直接落库并输出可撤销卡片；多笔批量自动生成待确认预览卡片。",
            "parameters": {
                "type": "object",
                "properties": {
                    "ledger_id": {"type": "string", "description": "目标账本 ID"},
                    "items": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 30,
                        "items": {
                            "type": "object",
                            "properties": {
                                "kind": {"type": "string", "enum": ["income", "expense", "transfer", "repayment", "refund"]},
                                "date": {"type": "string", "description": "记账日期 YYYY-MM-DD"},
                                "occurred_time": {"type": ["string", "null"], "description": "交易时间 HH:MM（24小时制精确到分钟）。凡是记录当日流水或描述/截图含时间时均须填写；未指明具体时刻的当日流水直接取最新 <runtime_context> 中的当前 HH:MM；若含秒则截断为 HH:MM"},
                                "amount": {"type": "string", "description": "正数金额字符串，最多两位小数，如 33.56"},
                                "source_account_id": {"type": ["string", "null"], "description": "支出/转账/还款/收入退回的流出账户 ID"},
                                "destination_account_id": {"type": ["string", "null"], "description": "收入/转账/还款/支出退款的流入账户 ID"},
                                "category_id": {"type": ["string", "null"], "description": "收支分类 ID（转账/还款须为空）"},
                                "refund_of_id": {"type": ["string", "null"], "description": "退款关联的原流水 ID（仅 refund 必填）"},
                                "memo": {"type": "string", "default": "", "description": "备注说明"},
                            },
                            "required": ["kind", "date", "amount"],
                        },
                    },
                },
                "required": ["ledger_id", "items"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "reconcile_account_balance",
            "description": "一键对账补差：输入资金账户当前实际余额，后端用整数分精确对比账面余额，自动计算差额并生成补差收入或支出提案来对齐余额。",
            "parameters": {
                "type": "object",
                "properties": {
                    "ledger_id": {"type": "string", "description": "记入补差流水的目标账本 ID（如日常账本）"},
                    "account_id": {"type": "string", "description": "要对齐余额的资金账户 ID"},
                    "actual_balance": {"type": "string", "description": "该账户当前真实余额十进制字符串（可为负数，如信用卡欠款 -1200.50）"},
                    "scope": {"type": "string", "enum": ["global", "ledger"], "default": "global", "description": "默认按跨账本全局余额对齐"},
                    "date": {"type": "string", "description": "补差日期 YYYY-MM-DD，默认今日"},
                    "category_id": {"type": "string", "description": "可选：指定补差使用的收支分类 ID，不传时自动匹配补差/调整/其他分类"},
                    "memo": {"type": "string", "description": "补差备注，默认自动生成对齐说明"},
                },
                "required": ["ledger_id", "account_id", "actual_balance"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "modify_or_void_transaction",
            "description": "修改已有有效流水的日期/金额/账户/分类/备注，或作废一笔错误流水（默认生成待确认预览卡片）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["update", "void"]},
                    "ledger_id": {"type": "string"},
                    "transaction_id": {"type": "string"},
                    "date": {"type": "string"},
                    "occurred_time": {"type": ["string", "null"], "description": "交易时间 HH:MM（24小时制，选填）"},
                    "amount": {"type": "string"},
                    "source_account_id": {"type": ["string", "null"]},
                    "destination_account_id": {"type": ["string", "null"]},
                    "category_id": {"type": ["string", "null"]},
                    "memo": {"type": "string"},
                    "void_reason": {"type": "string", "description": "作废原因（action=void 时必填）"},
                },
                "required": ["action", "ledger_id", "transaction_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_taxonomy",
            "description": "创建新账本、创建资金账户、创建收支分类或修改分类图标。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "enum": ["ledger", "account", "category"]},
                    "action": {"type": "string", "enum": ["create", "update_icon"], "default": "create"},
                    "ledger_id": {"type": "string", "description": "操作 account/category 时必填"},
                    "name": {"type": "string"},
                    "currency": {"type": "string", "default": "CNY"},
                    "account_type": {"type": "string", "enum": ["cash", "bank", "credit", "other"], "default": "bank"},
                    "opening_balance": {"type": "string", "default": "0.00"},
                    "category_kind": {"type": "string", "enum": ["income", "expense"]},
                    "category_id": {"type": "string"},
                    "icon": {"type": "string"},
                },
                "required": ["target", "action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_recurring_bill",
            "description": "新建周期账单、更新周期账单设置，或确认某期周期账单实际扣款落账。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["create", "update", "confirm_entry"]},
                    "ledger_id": {"type": "string"},
                    "bill_id": {"type": "string"},
                    "name": {"type": "string"},
                    "amount": {"type": "string"},
                    "account_id": {"type": "string"},
                    "category_id": {"type": "string"},
                    "first_due_date": {"type": "string"},
                    "interval_unit": {"type": "string", "enum": ["day", "week", "month", "year"], "default": "month"},
                    "interval_count": {"type": "integer", "minimum": 1, "maximum": 999, "default": 1},
                    "active": {"type": "boolean", "default": True},
                    "period": {"type": "string", "description": "confirm_entry 必填，计划扣款日 YYYY-MM-DD 或按月计划 YYYY-MM"},
                    "paid_date": {"type": "string", "description": "confirm_entry 实扣日期 YYYY-MM-DD，默认今日"},
                },
                "required": ["action", "ledger_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_physical_asset",
            "description": "管理个人实物资产（CNY）：新增物件、编辑物件、变更状态（holding/archived/disposed）或登记最新二手估值。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["create", "update", "change_status", "add_valuation"]},
                    "item_id": {"type": "string", "description": "update/change_status/add_valuation 必填"},
                    "name": {"type": "string"},
                    "category_id": {"type": "string", "default": "other"},
                    "unit_price": {"type": "string"},
                    "quantity": {"type": "integer", "minimum": 1, "default": 1},
                    "purchase_date": {"type": "string"},
                    "location": {"type": "string", "default": ""},
                    "emoji": {"type": "string", "default": ""},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "note": {"type": "string", "default": ""},
                    "status": {"type": "string", "enum": ["holding", "archived", "disposed"]},
                    "valuation_date": {"type": "string"},
                    "valuation_amount": {"type": "string"},
                    "valuation_note": {"type": "string", "default": ""},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "联网搜索公开网页信息（由 Exa 驱动）。适合查询商品参考价、促销好价（如什么值得买/京东/天猫公开价）、参数规格、用户口碑评测、同价位平替或汇率/消费攻略，便于结合账本预算给出消费决策建议。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "自然语言搜索查询，建议包含品牌、型号、规格及场景词（如“芙丽芳丝净润洗面霜 100g 京东 淘宝 价格 什么值得买 评测”）",
                    },
                    "objective": {
                        "type": "string",
                        "description": "本次搜索目标，说明优先参考哪些来源以及重点提取哪些价格/参数/口碑信息",
                    },
                    "num_results": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 8,
                        "default": 5,
                        "description": "返回搜索结果条数（1–8，默认 5）",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_fetch",
            "description": "读取指定公开网页 URL 的正文内容（Markdown 纯文本，单次最多 3 个链接）。适合在 web_search 摘要不足时跟进打开某条商品评测、什么值得买爆料页或官方规格页，或读取用户直接贴出的公开商品/文章链接。",
            "parameters": {
                "type": "object",
                "properties": {
                    "urls": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 3,
                        "items": {"type": "string"},
                        "description": "要读取的公开网页 http/https URL 列表（最多 3 个）",
                    },
                    "max_characters": {
                        "type": "integer",
                        "minimum": 500,
                        "maximum": 15000,
                        "default": 8000,
                        "description": "每个网页最多提取的字符数（默认 8000）",
                    },
                    "offset": {
                        "type": "integer",
                        "minimum": 0,
                        "default": 0,
                        "description": "可选：从第几个字符开始继续读取（分页用，默认 0）",
                    },
                },
                "required": ["urls"],
            },
        },
    },
]

WEB_TOOL_NAMES = frozenset({"web_search", "web_fetch"})


def active_tool_schemas() -> list[dict[str, Any]]:
    """按 .env 配置返回当前启用的 Tool Schema 列表。"""
    web_cfg = agent_crypto.load_web_search_settings()
    if web_cfg["enabled"]:
        return TOOL_SCHEMAS
    return [t for t in TOOL_SCHEMAS if t["function"]["name"] not in WEB_TOOL_NAMES]


def _owned_ledger(c, user_id: str, ledger_id: str) -> dict[str, Any]:
    row = c.execute(
        "SELECT * FROM ledgers WHERE id=? AND owner_user_id=?", (ledger_id, user_id)
    ).fetchone()
    if row is None:
        raise DomainError("账本不存在或无权访问", 404)
    return dict(row)


def _format_validation_error(exc: ValidationError) -> str:
    msgs = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err.get("loc", []))
        msg = err.get("msg", "参数无效")
        msgs.append(f"{loc}: {msg}" if loc else msg)
    return "；".join(msgs) or "参数校验失败"


def _normalize_money_str(value: Any, *, signed: bool = False, zero: bool = False) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = f"{Decimal(str(value)):.2f}"
    if not isinstance(value, str):
        raise DomainError("金额须为十进制字符串")
    cleaned = value.strip().replace(",", "").replace("¥", "").replace("￥", "")
    try:
        return display(money(cleaned, signed=signed, zero=zero))
    except ValueError as exc:
        raise DomainError(str(exc)) from exc


def _account_names_map(c, ledger_id: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for row in c.execute(
        """SELECT a.id, COALESCE(s.name, a.name) AS name, l.shared_account_id
           FROM accounts AS a
           LEFT JOIN account_links AS l ON l.account_id=a.id
           LEFT JOIN shared_accounts AS s ON s.id=l.shared_account_id
           WHERE a.ledger_id=?""",
        (ledger_id,),
    ):
        result[row["id"]] = row["name"]
        if row["shared_account_id"]:
            result[row["shared_account_id"]] = row["name"]
    for item in accounts.list_for_ledger(c, ledger_id):
        result[item["id"]] = item["name"]
        result[item["shared_account_id"]] = item["name"]
    return result


def _category_names_map(c, ledger_id: str) -> dict[str, dict[str, Any]]:
    return {
        row["id"]: dict(row)
        for row in c.execute("SELECT id,name,kind,icon FROM categories WHERE ledger_id=?", (ledger_id,))
    }


def _describe_accounts(kind: str, src_name: str | None, dst_name: str | None) -> str:
    if kind in ("transfer", "repayment"):
        return f"{src_name or '未指定'} → {dst_name or '未指定'}"
    if kind == "expense":
        return src_name or "未指定账户"
    if kind == "income":
        return dst_name or "未指定账户"
    return dst_name or src_name or "未指定账户"


def _previous_period(start_str: str, end_str: str) -> tuple[str, str]:
    start = date.fromisoformat(start_str)
    end = date.fromisoformat(end_str)
    end_last_day = monthrange(end.year, end.month)[1]
    if start.day == 1 and end.day == end_last_day:
        months = (end.year - start.year) * 12 + (end.month - start.month) + 1
        prev_end = start - timedelta(days=1)
        prev_start_total = (prev_end.year * 12 + (prev_end.month - 1)) - (months - 1)
        py, pm0 = divmod(prev_start_total, 12)
        prev_start = date(py, pm0 + 1, 1)
        return prev_start.isoformat(), prev_end.isoformat()
    span_days = (end - start).days + 1
    prev_end = start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=span_days - 1)
    return prev_start.isoformat(), prev_end.isoformat()


def _pct_change(current_cents: int, prev_cents: int) -> str | None:
    if prev_cents == 0:
        return None
    pct = (Decimal(current_cents - prev_cents) * Decimal(100)) / Decimal(abs(prev_cents))
    return f"{pct:+.1f}%"


def _pct_share(part_cents: int, total_cents: int) -> str:
    if total_cents <= 0:
        return "0.0%"
    pct = (Decimal(part_cents) * Decimal(100)) / Decimal(total_cents)
    return f"{pct:.1f}%"


def _enrich_stat_group(stat: dict[str, Any], prev_stat: dict[str, Any] | None = None) -> dict[str, Any]:
    total = stat["total"]
    inc_c = money(total["income"], signed=True, zero=True)
    net_exp_c = money(total["net_expense"], signed=True, zero=True)
    net_inc_c = money(total["net_income"], signed=True, zero=True)
    savings_rate = f"{(Decimal(net_inc_c) * Decimal(100) / Decimal(inc_c)):.1f}%" if inc_c > 0 else None

    expense_cats = []
    income_cats = []
    for cat in stat["categories"]:
        if cat["kind"] == "expense":
            val_c = money(cat["net_expense"], signed=True, zero=True)
            expense_cats.append({
                "category_id": cat["category_id"],
                "name": cat["name"],
                "net_expense": cat["net_expense"],
                "gross_expense": cat["gross_expense"],
                "refunds": cat["refunds"],
                "share": _pct_share(max(0, val_c), max(0, net_exp_c)),
                "_sort": val_c,
            })
        else:
            val_c = money(cat["income"], signed=True, zero=True)
            income_cats.append({
                "category_id": cat["category_id"],
                "name": cat["name"],
                "income": cat["income"],
                "share": _pct_share(max(0, val_c), max(0, inc_c)),
                "_sort": val_c,
            })
    expense_cats.sort(key=lambda x: x["_sort"], reverse=True)
    income_cats.sort(key=lambda x: x["_sort"], reverse=True)
    for lst in (expense_cats, income_cats):
        for item in lst:
            item.pop("_sort", None)

    result: dict[str, Any] = {
        "currency": stat["currency"],
        "start_date": stat["start_date"],
        "end_date": stat["end_date"],
        "total": {**total, "savings_rate": savings_rate},
        "months": stat["months"],
        "top_expense_categories": expense_cats[:12],
        "top_income_categories": income_cats[:10],
    }
    if prev_stat is not None:
        pt = prev_stat["total"]
        p_inc = money(pt["income"], signed=True, zero=True)
        p_exp = money(pt["net_expense"], signed=True, zero=True)
        p_net = money(pt["net_income"], signed=True, zero=True)
        result["previous_period"] = {
            "start_date": prev_stat["start_date"],
            "end_date": prev_stat["end_date"],
            "total": pt,
            "delta": {
                "income": display(inc_c - p_inc),
                "income_pct": _pct_change(inc_c, p_inc),
                "net_expense": display(net_exp_c - p_exp),
                "net_expense_pct": _pct_change(net_exp_c, p_exp),
                "net_income": display(net_inc_c - p_net),
                "net_income_pct": _pct_change(net_inc_c, p_net),
            },
        }
    return result


def _create_pending_action(
    c,
    user_id: str,
    action_type: str,
    payload: dict[str, Any],
    summary: dict[str, Any],
) -> dict[str, Any]:
    action_id = str(uuid4())
    created_at = db.now()
    c.execute(
        """INSERT INTO agent_pending_actions
           (id,user_id,message_id,action_type,payload_json,summary_json,status,result_json,created_at,resolved_at)
           VALUES(?,?,NULL,?,?,?,'pending',NULL,?,NULL)""",
        (
            action_id,
            user_id,
            action_type,
            json.dumps(payload, ensure_ascii=False),
            json.dumps(summary, ensure_ascii=False),
            created_at,
        ),
    )
    return {
        "type": "pending_action",
        "action_id": action_id,
        "action_type": action_type,
        "status": "pending",
        "created_at": created_at,
        **summary,
    }


def _should_confirm(write_mode: str, *, is_single_record: bool = False) -> bool:
    if write_mode == "auto_all":
        return False
    if write_mode == "confirm_all":
        return True
    # smart 模式：单笔常规流水直接落库并给一键撤销卡；其余写操作先出待确认卡片。
    return not is_single_record


def _now_hhmm() -> str:
    return datetime.now(assets.SHANGHAI).strftime("%H:%M")


def _normalize_occurred_time(raw: Any, date_str: str) -> str | None:
    text = str(raw or "").strip()
    if text:
        match = re.search(r"\b([01]?[0-9]|2[0-3]):([0-5][0-9])", text)
        if match:
            return f"{int(match.group(1)):02d}:{match.group(2)}"
        return text
    if date_str == assets.today():
        return _now_hhmm()
    return None


def _build_tx_model(raw: dict[str, Any]) -> TransactionIn:
    amount_str = _normalize_money_str(raw.get("amount"))
    date_str = str(raw.get("date") or assets.today()).strip()
    memo = str(raw.get("memo") or "").strip()
    if memo.lstrip().startswith(("=", "+", "-", "@")):
        memo = "· " + memo
    payload = {
        "external_key": raw.get("external_key") or f"agent-{uuid4().hex[:16]}",
        "kind": raw.get("kind"),
        "date": date_str,
        "occurred_time": _normalize_occurred_time(raw.get("occurred_time"), date_str),
        "amount": amount_str,
        "source_account_id": raw.get("source_account_id") or None,
        "destination_account_id": raw.get("destination_account_id") or None,
        "category_id": raw.get("category_id") or None,
        "refund_of_id": raw.get("refund_of_id") or None,
        "memo": memo,
    }
    try:
        return TransactionIn.model_validate(payload)
    except ValidationError as exc:
        raise DomainError(_format_validation_error(exc)) from exc


def _record_tx_card(c, ledger: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    acc_map = _account_names_map(c, ledger["id"])
    cat_map = _category_names_map(c, ledger["id"])
    src_name = acc_map.get(item.get("source_account_id") or "")
    dst_name = acc_map.get(item.get("destination_account_id") or "")
    cat = cat_map.get(item.get("category_id") or "")
    return {
        "type": "transaction_recorded",
        "ledger_id": ledger["id"],
        "ledger_name": ledger["name"],
        "currency": ledger["currency"],
        "transaction_id": item["id"],
        "kind": item["kind"],
        "kind_label": KIND_LABELS.get(item["kind"], item["kind"]),
        "date": item["date"],
        "occurred_time": item.get("occurred_time") or None,
        "amount": item["amount"],
        "category_name": cat["name"] if cat else "",
        "account_text": _describe_accounts(item["kind"], src_name, dst_name),
        "memo": item.get("memo") or "",
        "status": item.get("status", "active"),
    }


def _execute_action_payload(c, user_id: str, action_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    """在已开启的事务中实际执行任意已校验的写操作载荷。"""
    if action_type == "record_transactions":
        ledger = _owned_ledger(c, user_id, payload["ledger_id"])
        created_items = []
        cards = []
        for raw in payload["items"]:
            model = _build_tx_model(raw)
            item, _ = service.create_transaction(c, ledger["id"], model)
            created_items.append(item)
            cards.append(_record_tx_card(c, ledger, item))
        return {
            "ok": True,
            "count": len(created_items),
            "ledger_id": ledger["id"],
            "ledger_name": ledger["name"],
            "transactions": created_items,
            "cards": cards,
        }

    if action_type == "reconcile_account_balance":
        ledger = _owned_ledger(c, user_id, payload["ledger_id"])
        model = _build_tx_model(payload["transaction"])
        item, _ = service.create_transaction(c, ledger["id"], model)
        card = _record_tx_card(c, ledger, item)
        return {
            "ok": True,
            "ledger_id": ledger["id"],
            "transaction": item,
            "cards": [card],
        }

    if action_type == "update_transaction":
        ledger = _owned_ledger(c, user_id, payload["ledger_id"])
        row = service.scoped(c, "transactions", ledger["id"], payload["transaction_id"])
        detail = service.transaction_detail(c, ledger["id"], row)
        patch = payload["patch"]
        merged = {
            "revision": detail["revision"],
            "date": patch.get("date", detail["date"]),
            "occurred_time": patch["occurred_time"] if "occurred_time" in patch else detail.get("occurred_time"),
            "amount": _normalize_money_str(patch.get("amount", detail["amount"])),
            "source_account_id": patch["source_account_id"] if "source_account_id" in patch else detail["source_account_id"],
            "destination_account_id": patch["destination_account_id"] if "destination_account_id" in patch else detail["destination_account_id"],
            "category_id": patch["category_id"] if "category_id" in patch else detail["category_id"],
            "memo": patch.get("memo", detail["memo"]),
        }
        try:
            upd = TransactionUpdate.model_validate(merged)
        except ValidationError as exc:
            raise DomainError(_format_validation_error(exc)) from exc
        updated = service.update_transaction(c, ledger["id"], payload["transaction_id"], upd)
        return {"ok": True, "transaction": updated, "cards": [_record_tx_card(c, ledger, updated)]}

    if action_type == "void_transaction":
        ledger = _owned_ledger(c, user_id, payload["ledger_id"])
        reason = str(payload.get("void_reason") or "AI 助手协助作废").strip()
        voided = service.void_transaction(c, ledger["id"], payload["transaction_id"], reason)
        return {"ok": True, "transaction": voided, "cards": []}

    if action_type == "create_ledger":
        try:
            data = LedgerIn.model_validate({"name": payload["name"], "currency": payload.get("currency", "CNY")})
        except ValidationError as exc:
            raise DomainError(_format_validation_error(exc)) from exc
        created = service.create_ledger(c, data, user_id)
        return {"ok": True, "ledger": created, "cards": []}

    if action_type == "create_account":
        ledger = _owned_ledger(c, user_id, payload["ledger_id"])
        try:
            data = AccountIn.model_validate({
                "external_key": payload.get("external_key") or f"agent-acc-{uuid4().hex[:12]}",
                "name": payload["name"],
                "type": payload.get("account_type", "bank"),
                "opening_balance": _normalize_money_str(payload.get("opening_balance", "0.00"), signed=True, zero=True),
            })
        except ValidationError as exc:
            raise DomainError(_format_validation_error(exc)) from exc
        item, _ = service.create_account(c, ledger["id"], data)
        return {"ok": True, "account": item, "cards": []}

    if action_type == "create_category":
        ledger = _owned_ledger(c, user_id, payload["ledger_id"])
        try:
            data = CategoryIn.model_validate({
                "external_key": payload.get("external_key") or f"agent-cat-{uuid4().hex[:12]}",
                "name": payload["name"],
                "kind": payload["category_kind"],
                "icon": payload.get("icon") or "tag",
            })
        except ValidationError as exc:
            raise DomainError(_format_validation_error(exc)) from exc
        item, _ = service.create_category(c, ledger["id"], data)
        return {"ok": True, "category": item, "cards": []}

    if action_type == "update_category_icon":
        ledger = _owned_ledger(c, user_id, payload["ledger_id"])
        try:
            icon_in = CategoryIconIn.model_validate({"icon": payload["icon"]})
        except ValidationError as exc:
            raise DomainError(_format_validation_error(exc)) from exc
        updated = service.update_category_icon(c, ledger["id"], payload["category_id"], icon_in.icon)
        return {"ok": True, "category": updated, "cards": []}

    if action_type == "recurring_create":
        ledger = _owned_ledger(c, user_id, payload["ledger_id"])
        try:
            data = RecurringBillIn.model_validate({
                "external_key": payload.get("external_key") or f"agent-rec-{uuid4().hex[:12]}",
                "name": payload["name"],
                "amount": _normalize_money_str(payload["amount"]),
                "account_id": payload["account_id"],
                "category_id": payload["category_id"],
                "first_due_date": payload["first_due_date"],
                "interval_unit": payload.get("interval_unit", "month"),
                "interval_count": int(payload.get("interval_count", 1)),
            })
        except ValidationError as exc:
            raise DomainError(_format_validation_error(exc)) from exc
        item, _ = recurring.create(c, ledger["id"], data)
        return {"ok": True, "recurring_bill": item, "cards": []}

    if action_type == "recurring_update":
        ledger = _owned_ledger(c, user_id, payload["ledger_id"])
        bill = service.scoped(c, "recurring_bills", ledger["id"], payload["bill_id"])
        try:
            data = RecurringBillUpdate.model_validate({
                "name": payload.get("name", bill["name"]),
                "amount": _normalize_money_str(payload.get("amount", display(bill["amount_cents"]))),
                "account_id": payload.get("account_id", bill["account_id"]),
                "category_id": payload.get("category_id", bill["category_id"]),
                "active": bool(payload["active"]) if "active" in payload else bool(bill["active"]),
                "interval_unit": payload.get("interval_unit"),
                "interval_count": payload.get("interval_count"),
            })
        except ValidationError as exc:
            raise DomainError(_format_validation_error(exc)) from exc
        updated = recurring.update(c, ledger["id"], payload["bill_id"], data)
        return {"ok": True, "recurring_bill": updated, "cards": []}

    if action_type == "recurring_confirm":
        ledger = _owned_ledger(c, user_id, payload["ledger_id"])
        try:
            entry_in = RecurringEntryIn.model_validate({
                "paid_date": payload.get("paid_date") or assets.today(),
                "amount": _normalize_money_str(payload["amount"]),
            })
        except ValidationError as exc:
            raise DomainError(_format_validation_error(exc)) from exc
        tx, _ = recurring.confirm(c, ledger["id"], payload["bill_id"], payload["period"], entry_in)
        return {"ok": True, "transaction": tx, "cards": [_record_tx_card(c, ledger, tx)]}

    if action_type == "asset_create":
        day = assets.today()
        try:
            data = AssetCreate.model_validate({
                "id": payload.get("item_id") or f"asset-{uuid4().hex[:12]}",
                "name": payload["name"],
                "category_id": payload.get("category_id") or "other",
                "unit_price": _normalize_money_str(payload["unit_price"], zero=True),
                "quantity": int(payload.get("quantity", 1)),
                "purchase_date": payload.get("purchase_date") or day,
                "location": payload.get("location") or "",
                "emoji": payload.get("emoji") or "",
                "tags": payload.get("tags") or [],
                "note": payload.get("note") or "",
            })
        except ValidationError as exc:
            raise DomainError(_format_validation_error(exc)) from exc
        row = assets.create_item(c, user_id, data, day)
        return {"ok": True, "asset": assets.detail(c, user_id, row, day), "cards": []}

    if action_type == "asset_update":
        day = assets.today()
        existing = assets.item(c, user_id, payload["item_id"])
        try:
            data = AssetUpdate.model_validate({
                "revision": existing["revision"],
                "name": payload.get("name", existing["name"]),
                "category_id": payload.get("category_id", existing["category_id"]),
                "unit_price": _normalize_money_str(payload.get("unit_price", display(existing["unit_cents"])), zero=True),
                "quantity": int(payload.get("quantity", existing["quantity"])),
                "purchase_date": payload.get("purchase_date", existing["purchase_date"]),
                "location": payload.get("location", existing["location"]),
                "emoji": payload.get("emoji", existing["emoji"]),
                "tags": payload.get("tags", json.loads(existing["tags"])),
                "note": payload.get("note", existing["note"]),
            })
        except ValidationError as exc:
            raise DomainError(_format_validation_error(exc)) from exc
        row = assets.update_item(c, user_id, payload["item_id"], data, day)
        return {"ok": True, "asset": assets.detail(c, user_id, row, day), "cards": []}

    if action_type == "asset_change_status":
        day = assets.today()
        existing = assets.item(c, user_id, payload["item_id"])
        try:
            data = AssetStatus.model_validate({"revision": existing["revision"], "status": payload["status"]})
        except ValidationError as exc:
            raise DomainError(_format_validation_error(exc)) from exc
        row = assets.change_status(c, user_id, payload["item_id"], data, day)
        return {"ok": True, "asset": assets.detail(c, user_id, row, day), "cards": []}

    if action_type == "asset_add_valuation":
        day = assets.today()
        try:
            data = ValuationCreate.model_validate({
                "id": f"val-{uuid4().hex[:12]}",
                "date": payload.get("valuation_date") or day,
                "amount": _normalize_money_str(payload["valuation_amount"], zero=True),
                "note": payload.get("valuation_note") or "",
            })
        except ValidationError as exc:
            raise DomainError(_format_validation_error(exc)) from exc
        row = assets.add_valuation(c, user_id, payload["item_id"], data, day)
        return {"ok": True, "asset": assets.detail(c, user_id, row, day), "cards": []}

    raise DomainError(f"未知的待确认动作类型：{action_type}", 400)


def execute_pending_action(db_path: str, user_id: str, action_id: str) -> dict[str, Any]:
    actor = db.audit_actor.set(user_id)
    try:
        with db.transaction(db_path) as c:
            row = c.execute(
                "SELECT * FROM agent_pending_actions WHERE id=? AND user_id=?",
                (action_id, user_id),
            ).fetchone()
            if row is None:
                raise DomainError("待确认操作不存在或无权访问", 404)
            if row["status"] == "executed":
                return {
                    "id": row["id"],
                    "status": "executed",
                    "result": json.loads(row["result_json"] or "{}"),
                    "already_executed": True,
                }
            if row["status"] != "pending":
                raise DomainError(f"该操作当前状态为 {row['status']}，不可再执行", 409)
            payload = json.loads(row["payload_json"])
            result = _execute_action_payload(c, user_id, row["action_type"], payload)
            resolved_at = db.now()
            c.execute(
                "UPDATE agent_pending_actions SET status='executed', result_json=?, resolved_at=? WHERE id=?",
                (json.dumps(result, ensure_ascii=False), resolved_at, action_id),
            )
            return {"id": action_id, "status": "executed", "result": result, "resolved_at": resolved_at}
    finally:
        db.audit_actor.reset(actor)


def cancel_pending_action(db_path: str, user_id: str, action_id: str) -> dict[str, Any]:
    with db.transaction(db_path) as c:
        row = c.execute(
            "SELECT * FROM agent_pending_actions WHERE id=? AND user_id=?",
            (action_id, user_id),
        ).fetchone()
        if row is None:
            raise DomainError("待确认操作不存在或无权访问", 404)
        if row["status"] == "cancelled":
            return {"id": action_id, "status": "cancelled"}
        if row["status"] != "pending":
            raise DomainError("该操作已执行或已结束，不可取消", 409)
        resolved_at = db.now()
        c.execute(
            "UPDATE agent_pending_actions SET status='cancelled', resolved_at=? WHERE id=?",
            (resolved_at, action_id),
        )
        return {"id": action_id, "status": "cancelled", "resolved_at": resolved_at}


def _dry_validate_action(db_path: str, user_id: str, action_type: str, payload: dict[str, Any]) -> None:
    """用回滚事务提前验证写操作载荷，确保生成的待确认卡片 100% 合法可执行。"""
    actor = db.audit_actor.set(user_id)
    try:
        with db.transaction(db_path, rollback=True) as c:
            _execute_action_payload(c, user_id, action_type, payload)
    finally:
        db.audit_actor.reset(actor)


def _find_reconcile_category(c, ledger_id: str, kind: str) -> dict[str, Any] | None:
    rows = [
        dict(r)
        for r in c.execute(
            "SELECT id,name,kind FROM categories WHERE ledger_id=? AND kind=? ORDER BY external_key",
            (ledger_id, kind),
        )
    ]
    if not rows:
        return None
    for kw in ("补差", "平账", "对账", "调整", "调账", "AA", "其他"):
        for row in rows:
            if kw.lower() in row["name"].lower():
                return row
    return rows[0]


def dispatch_tool(
    db_path: str,
    user_id: str,
    write_mode: str,
    name: str,
    arguments: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]], bool]:
    """执行单个 Tool，返回 (给模型的JSON结果, 前端展示卡片列表, 是否实际写入了财务数据)。"""
    args = arguments if isinstance(arguments, dict) else {}
    actor = db.audit_actor.set(user_id)
    try:
        if name == "load_skill":
            skill_name = str(args.get("skill_name") or "").strip()
            with db.reading(db_path) as c:
                skill = agent_prompts.find_skill(c, user_id, skill_name)
            if not skill:
                return {"error": f"未找到已启用的 Skill：{skill_name}"}, [], False
            return {
                "name": skill["name"],
                "title": skill["title"],
                "instructions": skill["instructions"],
            }, [], False

        if name == "manage_memory":
            action = str(args.get("action") or "list")
            if action == "list":
                with db.reading(db_path) as c:
                    rows = [
                        dict(r)
                        for r in c.execute(
                            "SELECT id,category,content,updated_at FROM agent_memories WHERE user_id=? ORDER BY updated_at DESC",
                            (user_id,),
                        )
                    ]
                return {"memories": rows}, [], False
            if action == "save":
                content = str(args.get("content") or "").strip()
                if not content or len(content) > 300:
                    return {"error": "记忆内容需为 1–300 字符"}, [], False
                category = str(args.get("category") or "habit")
                if category not in ("habit", "mapping", "budget", "note"):
                    category = "habit"
                with db.transaction(db_path) as c:
                    count = c.execute("SELECT COUNT(*) FROM agent_memories WHERE user_id=?", (user_id,)).fetchone()[0]
                    if count >= 50:
                        return {"error": "长期记忆已达 50 条上限，请先删除不需要的记忆"}, [], False
                    dup = c.execute(
                        "SELECT id FROM agent_memories WHERE user_id=? AND content=?",
                        (user_id, content),
                    ).fetchone()
                    if dup:
                        return {"saved": False, "id": dup["id"], "message": "相同记忆已存在"}, [], False
                    mem_id = str(uuid4())
                    ts = db.now()
                    c.execute(
                        "INSERT INTO agent_memories(id,user_id,category,content,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                        (mem_id, user_id, category, content, ts, ts),
                    )
                return {"saved": True, "id": mem_id, "category": category, "content": content}, [], False
            if action == "delete":
                mem_id = str(args.get("memory_id") or "").strip()
                if not mem_id:
                    return {"error": "请提供要删除的 memory_id"}, [], False
                with db.transaction(db_path) as c:
                    cur = c.execute("DELETE FROM agent_memories WHERE id=? AND user_id=?", (mem_id, user_id))
                return {"deleted": cur.rowcount > 0, "id": mem_id}, [], False
            return {"error": f"不支持的 action：{action}"}, [], False

        if name == "get_workspace_context":
            as_of = args.get("as_of")
            if as_of:
                iso_date(str(as_of))
            with db.reading(db_path) as c:
                ledgers_rows = [
                    dict(r)
                    for r in c.execute(
                        "SELECT id,name,currency,created_at FROM ledgers WHERE owner_user_id=? ORDER BY created_at,id",
                        (user_id,),
                    )
                ]
                detailed_ledgers = []
                for book in ledgers_rows:
                    cats = [
                        dict(r)
                        for r in c.execute(
                            "SELECT id,name,kind,icon FROM categories WHERE ledger_id=? ORDER BY kind,external_key",
                            (book["id"],),
                        )
                    ]
                    accs = accounts.list_for_ledger(c, book["id"])
                    bal = accounts.ledger_balances(c, book["id"], as_of)
                    detailed_ledgers.append({
                        "id": book["id"],
                        "name": book["name"],
                        "currency": book["currency"],
                        "ledger_net_balance": bal["net_balance"],
                        "categories": cats,
                        "accounts": [
                            {
                                "id": a["id"],
                                "shared_account_id": a["shared_account_id"],
                                "name": a["name"],
                                "type": a["type"],
                                "opening_balance": a["opening_balance"],
                            }
                            for a in accs
                        ],
                    })
                global_bal = accounts.balance_groups(c, user_id, as_of)
            return {
                "today": assets.today(),
                "as_of": as_of,
                "ledgers": detailed_ledgers,
                "global_balances": global_bal,
            }, [], False

        if name == "search_transactions":
            ledger_id = str(args.get("ledger_id") or "").strip()
            limit = max(1, min(100, int(args.get("limit") or 30)))
            status = str(args.get("status") or "active")
            if status not in ("active", "void", "all"):
                status = "active"
            sort = "oldest" if args.get("sort") == "oldest" else "newest"
            min_c = money(_normalize_money_str(args["min_amount"], zero=True), zero=True) if args.get("min_amount") else None
            max_c = money(_normalize_money_str(args["max_amount"], zero=True), zero=True) if args.get("max_amount") else None
            keyword = str(args.get("keyword") or "").strip()
            start_date = iso_date(str(args["start_date"])) if args.get("start_date") else None
            end_date = iso_date(str(args["end_date"])) if args.get("end_date") else None
            with db.reading(db_path) as c:
                ledger = _owned_ledger(c, user_id, ledger_id)
                conditions, params = ["t.ledger_id=?"], [ledger_id]
                if start_date:
                    conditions.append("t.date>=?")
                    params.append(start_date)
                if end_date:
                    conditions.append("t.date<=?")
                    params.append(end_date)
                if args.get("kind"):
                    conditions.append("t.kind=?")
                    params.append(str(args["kind"]))
                if args.get("category_id"):
                    service.scoped(c, "categories", ledger_id, str(args["category_id"]))
                    conditions.append("t.category_id=?")
                    params.append(str(args["category_id"]))
                if args.get("account_id"):
                    shared_id = accounts.resolve(c, ledger_id, str(args["account_id"]))["id"]
                    conditions.append(
                        "(t.source_account_id IN (SELECT account_id FROM account_links WHERE shared_account_id=?) "
                        "OR t.destination_account_id IN (SELECT account_id FROM account_links WHERE shared_account_id=?))"
                    )
                    params.extend([shared_id, shared_id])
                if status != "all":
                    conditions.append("t.status=?")
                    params.append(status)
                if min_c is not None:
                    conditions.append("t.amount_cents>=?")
                    params.append(min_c)
                if max_c is not None:
                    conditions.append("t.amount_cents<=?")
                    params.append(max_c)
                if keyword:
                    like = f"%{keyword}%"
                    conditions.append(
                        "(t.memo LIKE ? OR COALESCE(cat.name,'') LIKE ? "
                        "OR COALESCE(src_s.name,'') LIKE ? OR COALESCE(dst_s.name,'') LIKE ?)"
                    )
                    params.extend([like, like, like, like])
                where = " AND ".join(conditions)
                join_sql = """
                    FROM transactions AS t
                    LEFT JOIN transaction_times AS tt ON tt.transaction_id=t.id
                    LEFT JOIN categories AS cat ON cat.id=t.category_id AND cat.ledger_id=t.ledger_id
                    LEFT JOIN account_links AS src_l ON src_l.account_id=t.source_account_id
                    LEFT JOIN shared_accounts AS src_s ON src_s.id=src_l.shared_account_id
                    LEFT JOIN account_links AS dst_l ON dst_l.account_id=t.destination_account_id
                    LEFT JOIN shared_accounts AS dst_s ON dst_s.id=dst_l.shared_account_id
                """
                total = c.execute(f"SELECT COUNT(*) {join_sql} WHERE {where}", params).fetchone()[0]
                ordering = (
                    "t.date DESC, COALESCE(tt.occurred_time, '') DESC, t.id DESC"
                    if sort == "newest"
                    else "t.date ASC, COALESCE(tt.occurred_time, '') ASC, t.id ASC"
                )
                rows = c.execute(
                    f"SELECT t.*, tt.occurred_time {join_sql} WHERE {where} ORDER BY {ordering} LIMIT ?",
                    [*params, limit],
                ).fetchall()
                items = service.transaction_outputs(c, rows)
                acc_map = _account_names_map(c, ledger_id)
                cat_map = _category_names_map(c, ledger_id)
                sum_cents = 0
                enriched = []
                for it in items:
                    sum_cents += money(it["amount"])
                    cat = cat_map.get(it.get("category_id") or "")
                    enriched.append({
                        "id": it["id"],
                        "kind": it["kind"],
                        "date": it["date"],
                        "occurred_time": it.get("occurred_time"),
                        "amount": it["amount"],
                        "category_id": it.get("category_id"),
                        "category_name": cat["name"] if cat else None,
                        "source_account_id": it.get("source_account_id"),
                        "source_account_name": acc_map.get(it.get("source_account_id") or "") or it.get("source_account_archived_name"),
                        "destination_account_id": it.get("destination_account_id"),
                        "destination_account_name": acc_map.get(it.get("destination_account_id") or "") or it.get("destination_account_archived_name"),
                        "refund_of_id": it.get("refund_of_id"),
                        "memo": it.get("memo") or "",
                        "status": it.get("status"),
                        "void_reason": it.get("void_reason") or "",
                    })
            return {
                "ledger_id": ledger["id"],
                "ledger_name": ledger["name"],
                "currency": ledger["currency"],
                "total_matched": total,
                "returned_count": len(enriched),
                "returned_amount_sum": display(sum_cents),
                "items": enriched,
            }, [], False

        if name == "analyze_finances":
            scope = str(args.get("scope") or "ledger")
            start_date = iso_date(str(args["start_date"])) if args.get("start_date") else None
            end_date = iso_date(str(args["end_date"])) if args.get("end_date") else None
            if start_date and end_date and start_date > end_date:
                raise DomainError("开始日期不可晚于结束日期")
            compare = bool(args.get("compare_previous_period", True)) and bool(start_date and end_date)
            prev_range = _previous_period(start_date, end_date) if compare and start_date and end_date else None
            with db.reading(db_path) as c:
                if scope == "combined":
                    ledger_ids = args.get("ledger_ids")
                    cur = service.combined_statistics(c, user_id, ledger_ids, start_date, end_date)
                    prev_by_currency: dict[str, dict[str, Any]] = {}
                    if prev_range:
                        prev = service.combined_statistics(c, user_id, ledger_ids, prev_range[0], prev_range[1])
                        prev_by_currency = {g["currency"]: g for g in prev["groups"]}
                    return {
                        "scope": "combined",
                        "ledger_count": cur["ledger_count"],
                        "groups": [
                            _enrich_stat_group(g, prev_by_currency.get(g["currency"]))
                            for g in cur["groups"]
                        ],
                    }, [], False
                ledger_id = str(args.get("ledger_id") or "").strip()
                ledger = _owned_ledger(c, user_id, ledger_id)
                cur = service.statistics(c, ledger_id, start_date, end_date)
                prev = service.statistics(c, ledger_id, prev_range[0], prev_range[1]) if prev_range else None
                return {
                    "scope": "ledger",
                    "ledger_id": ledger["id"],
                    "ledger_name": ledger["name"],
                    **_enrich_stat_group(cur, prev),
                }, [], False

        if name == "inspect_recurring_and_assets":
            domain = str(args.get("domain") or "both")
            result: dict[str, Any] = {"today": assets.today()}
            with db.reading(db_path) as c:
                if domain in ("recurring", "both"):
                    ledger_id = str(args.get("ledger_id") or "").strip()
                    if not ledger_id:
                        first = c.execute(
                            "SELECT id FROM ledgers WHERE owner_user_id=? ORDER BY created_at,id LIMIT 1",
                            (user_id,),
                        ).fetchone()
                        ledger_id = first["id"] if first else ""
                    if ledger_id:
                        ledger = _owned_ledger(c, user_id, ledger_id)
                        month_key = str(args.get("month") or assets.today()[:7])
                        month_data = recurring.list_month(c, ledger_id, month_key)
                        acc_map = _account_names_map(c, ledger_id)
                        cat_map = _category_names_map(c, ledger_id)
                        today_str = assets.today()
                        items = []
                        overdue_pending = 0
                        for item in month_data["items"]:
                            if item["status"] == "pending" and item["due_date"] and item["due_date"] <= today_str:
                                overdue_pending += 1
                            items.append({
                                **item,
                                "account_name": acc_map.get(item["account_id"], ""),
                                "category_name": (cat_map.get(item["category_id"]) or {}).get("name", ""),
                            })
                        result["recurring"] = {
                            "ledger_id": ledger["id"],
                            "ledger_name": ledger["name"],
                            "currency": ledger["currency"],
                            "month": month_key,
                            "overdue_or_due_pending_count": overdue_pending,
                            "items": items,
                        }
                    else:
                        result["recurring"] = {"items": [], "note": "当前尚未创建任何账本"}
                if domain in ("assets", "both"):
                    inv = assets.inventory(c, user_id, assets.today())
                    result["physical_assets"] = inv
            return result, [], False

        if name == "record_transactions":
            ledger_id = str(args.get("ledger_id") or "").strip()
            raw_items = args.get("items") or []
            if not isinstance(raw_items, list) or not raw_items:
                raise DomainError("请提供至少一笔流水记录")
            if len(raw_items) > 30:
                raise DomainError("单次最多处理 30 笔流水")
            normalized_items = []
            for raw in raw_items:
                if not isinstance(raw, dict):
                    raise DomainError("流水条目格式无效")
                model = _build_tx_model(raw)
                normalized_items.append(model.model_dump())
            payload = {"ledger_id": ledger_id, "items": normalized_items}
            _dry_validate_action(db_path, user_id, "record_transactions", payload)

            is_single = len(normalized_items) == 1
            if _should_confirm(write_mode, is_single_record=is_single):
                with db.transaction(db_path) as c:
                    ledger = _owned_ledger(c, user_id, ledger_id)
                    acc_map = _account_names_map(c, ledger_id)
                    cat_map = _category_names_map(c, ledger_id)
                    details = []
                    total_cents = 0
                    for item in normalized_items:
                        total_cents += money(item["amount"])
                        cat = cat_map.get(item.get("category_id") or "")
                        src_name = acc_map.get(item.get("source_account_id") or "")
                        dst_name = acc_map.get(item.get("destination_account_id") or "")
                        time_part = f" {item['occurred_time']}" if item.get("occurred_time") else ""
                        details.append(
                            f"{item['date']}{time_part} · {KIND_LABELS.get(item['kind'], item['kind'])} "
                            f"{ledger['currency']} {item['amount']} · "
                            f"{(cat['name'] + ' · ') if cat else ''}"
                            f"{_describe_accounts(item['kind'], src_name, dst_name)}"
                            f"{(' · ' + item['memo']) if item.get('memo') else ''}"
                        )
                    card = _create_pending_action(
                        c,
                        user_id,
                        "record_transactions",
                        payload,
                        {
                            "title": f"待确认记账（{len(normalized_items)} 笔 · {ledger['name']}）",
                            "subtitle": f"合计 {ledger['currency']} {display(total_cents)}",
                            "details": details,
                        },
                    )
                return {
                    "status": "pending_confirmation",
                    "action_id": card["action_id"],
                    "count": len(normalized_items),
                    "message": "已生成待确认记账预览卡片，请等待用户在界面点击「确认执行」。",
                }, [card], False

            with db.transaction(db_path) as c:
                res = _execute_action_payload(c, user_id, "record_transactions", payload)
            return {
                "status": "executed",
                "count": res["count"],
                "ledger_name": res["ledger_name"],
                "transactions": res["transactions"],
            }, res["cards"], True

        if name == "reconcile_account_balance":
            ledger_id = str(args.get("ledger_id") or "").strip()
            account_id = str(args.get("account_id") or "").strip()
            actual_str = _normalize_money_str(args.get("actual_balance"), signed=True, zero=True)
            actual_cents = money(actual_str, signed=True, zero=True)
            scope = "ledger" if args.get("scope") == "ledger" else "global"
            day = iso_date(str(args["date"])) if args.get("date") else assets.today()

            with db.reading(db_path) as c:
                ledger = _owned_ledger(c, user_id, ledger_id)
                resolved = accounts.resolve(c, ledger_id, account_id)
                if scope == "global":
                    groups = accounts.balance_groups(c, user_id, day)["groups"]
                    current_str = None
                    for grp in groups:
                        if grp["currency"] == ledger["currency"]:
                            for it in grp["items"]:
                                if it["id"] == resolved["id"]:
                                    current_str = it["balance"]
                                    break
                    if current_str is None:
                        raise DomainError("未能查询到该资金账户的全局余额")
                else:
                    lbal = accounts.ledger_balances(c, ledger_id, day)
                    current_str = display(resolved["opening_cents"])
                    for it in lbal["items"]:
                        if it["shared_account_id"] == resolved["id"]:
                            current_str = it["balance"]
                            break
                current_cents = money(current_str, signed=True, zero=True)
                diff_cents = actual_cents - current_cents
                if diff_cents == 0:
                    return {
                        "already_balanced": True,
                        "account_name": resolved["name"],
                        "book_balance": current_str,
                        "actual_balance": actual_str,
                        "diff": "0.00",
                        "message": "当前账面余额与实际余额完全一致，无需补差。",
                    }, [], False

                kind = "income" if diff_cents > 0 else "expense"
                cat_id = str(args.get("category_id") or "").strip()
                if cat_id:
                    cat = service.scoped(c, "categories", ledger_id, cat_id)
                    if cat["kind"] != kind:
                        raise DomainError(f"补差需要{KIND_LABELS[kind]}分类，所选分类类型不匹配")
                else:
                    cat = _find_reconcile_category(c, ledger_id, kind)
                    if not cat:
                        raise DomainError(f"账本「{ledger['name']}」尚未创建{KIND_LABELS[kind]}分类，请先新建分类后再补差")
                amount_str = display(abs(diff_cents))
                memo = str(args.get("memo") or "").strip() or (
                    f"对账补差：{resolved['name']}（账面 {current_str} → 实际 {actual_str}）"
                )
                tx_payload = _build_tx_model({
                    "kind": kind,
                    "date": day,
                    "occurred_time": _now_hhmm() if day == assets.today() else None,
                    "amount": amount_str,
                    "source_account_id": resolved["id"] if kind == "expense" else None,
                    "destination_account_id": resolved["id"] if kind == "income" else None,
                    "category_id": cat["id"],
                    "memo": memo,
                }).model_dump()

            payload = {
                "ledger_id": ledger_id,
                "account_id": resolved["id"],
                "account_name": resolved["name"],
                "scope": scope,
                "book_balance": current_str,
                "actual_balance": actual_str,
                "diff": display(diff_cents),
                "transaction": tx_payload,
            }
            _dry_validate_action(db_path, user_id, "reconcile_account_balance", payload)

            if _should_confirm(write_mode):
                with db.transaction(db_path) as c:
                    card = _create_pending_action(
                        c,
                        user_id,
                        "reconcile_account_balance",
                        payload,
                        {
                            "title": f"待确认对账补差 · {resolved['name']}",
                            "subtitle": f"{current_str} → {actual_str}（差额 {'+' if diff_cents > 0 else ''}{display(diff_cents)} {ledger['currency']}）",
                            "details": [
                                f"目标账本：{ledger['name']}（按{'跨账本全局' if scope == 'global' else '单账本'}余额口径）",
                                f"补差流水：{day} · {KIND_LABELS[kind]} {ledger['currency']} {amount_str} · 分类「{cat['name']}」",
                                f"备注：{memo}",
                            ],
                        },
                    )
                return {
                    "status": "pending_confirmation",
                    "action_id": card["action_id"],
                    "account_name": resolved["name"],
                    "book_balance": current_str,
                    "actual_balance": actual_str,
                    "diff": display(diff_cents),
                    "adjustment_kind": kind,
                    "adjustment_amount": amount_str,
                    "category_name": cat["name"],
                    "message": "已生成对账补差待确认卡片，请提示用户核对差额后点击确认。",
                }, [card], False

            with db.transaction(db_path) as c:
                res = _execute_action_payload(c, user_id, "reconcile_account_balance", payload)
            return {
                "status": "executed",
                "account_name": resolved["name"],
                "book_balance": current_str,
                "actual_balance": actual_str,
                "diff": display(diff_cents),
                "transaction": res["transaction"],
            }, res["cards"], True

        if name == "modify_or_void_transaction":
            action = str(args.get("action") or "")
            ledger_id = str(args.get("ledger_id") or "").strip()
            tx_id = str(args.get("transaction_id") or "").strip()
            with db.reading(db_path) as c:
                ledger = _owned_ledger(c, user_id, ledger_id)
                old_row = service.scoped(c, "transactions", ledger_id, tx_id)
                old_detail = service.transaction_detail(c, ledger_id, old_row)
                acc_map = _account_names_map(c, ledger_id)
                cat_map = _category_names_map(c, ledger_id)

            if action == "void":
                reason = str(args.get("void_reason") or "").strip()
                if not reason:
                    raise DomainError("作废流水必须提供作废原因（void_reason）")
                safe_text(reason)
                payload = {"ledger_id": ledger_id, "transaction_id": tx_id, "void_reason": reason}
                _dry_validate_action(db_path, user_id, "void_transaction", payload)
                if _should_confirm(write_mode):
                    old_cat = (cat_map.get(old_detail.get("category_id") or "") or {}).get("name", "")
                    old_src = acc_map.get(old_detail.get("source_account_id") or "")
                    old_dst = acc_map.get(old_detail.get("destination_account_id") or "")
                    old_acc = _describe_accounts(old_detail["kind"], old_src, old_dst)
                    void_details = [
                        part
                        for part in (
                            old_cat or "无分类",
                            old_acc if old_acc and old_acc != "未指定账户" else "",
                            old_detail.get("memo") or "",
                            f"原因：{reason}",
                        )
                        if part
                    ]
                    with db.transaction(db_path) as c:
                        card = _create_pending_action(
                            c,
                            user_id,
                            "void_transaction",
                            payload,
                            {
                                "title": f"待确认作废流水 · {ledger['name']}",
                                "subtitle": f"{old_detail['date']} · {KIND_LABELS.get(old_detail['kind'], old_detail['kind'])} {ledger['currency']} {old_detail['amount']}",
                                "details": void_details,
                            },
                        )
                    return {
                        "status": "pending_confirmation",
                        "action_id": card["action_id"],
                        "message": "已生成作废确认卡片，请等待用户点击确认。",
                    }, [card], False
                with db.transaction(db_path) as c:
                    res = _execute_action_payload(c, user_id, "void_transaction", payload)
                return {"status": "executed", "transaction": res["transaction"]}, [], True

            if action == "update":
                patch: dict[str, Any] = {}
                for field in ("date", "occurred_time", "amount", "source_account_id", "destination_account_id", "category_id", "memo"):
                    if field in args and args[field] is not None:
                        patch[field] = args[field]
                if not patch:
                    raise DomainError("请至少提供一个需要修改的字段")
                payload = {"ledger_id": ledger_id, "transaction_id": tx_id, "patch": patch}
                _dry_validate_action(db_path, user_id, "update_transaction", payload)
                if _should_confirm(write_mode):
                    changes_desc = []
                    if "date" in patch and patch["date"] != old_detail["date"]:
                        changes_desc.append(f"日期：{old_detail['date']} → {patch['date']}")
                    if "occurred_time" in patch and patch["occurred_time"] != old_detail.get("occurred_time"):
                        changes_desc.append(f"时间：{old_detail.get('occurred_time') or '未记录'} → {patch['occurred_time'] or '空'}")
                    if "amount" in patch:
                        new_amt = _normalize_money_str(patch["amount"])
                        if new_amt != old_detail["amount"]:
                            changes_desc.append(f"金额：{old_detail['amount']} → {new_amt}")
                    if "category_id" in patch and patch["category_id"] != old_detail.get("category_id"):
                        old_c = (cat_map.get(old_detail.get("category_id") or "") or {}).get("name", "无")
                        new_c = (cat_map.get(patch["category_id"] or "") or {}).get("name", "无")
                        changes_desc.append(f"分类：{old_c} → {new_c}")
                    if "source_account_id" in patch and patch["source_account_id"] != old_detail.get("source_account_id"):
                        changes_desc.append(
                            f"流出账户：{acc_map.get(old_detail.get('source_account_id') or '', '无')} → {acc_map.get(patch['source_account_id'] or '', '无')}"
                        )
                    if "destination_account_id" in patch and patch["destination_account_id"] != old_detail.get("destination_account_id"):
                        changes_desc.append(
                            f"流入账户：{acc_map.get(old_detail.get('destination_account_id') or '', '无')} → {acc_map.get(patch['destination_account_id'] or '', '无')}"
                        )
                    if "memo" in patch and patch["memo"] != old_detail.get("memo"):
                        changes_desc.append(f"备注：{old_detail.get('memo') or '空'} → {patch['memo'] or '空'}")
                    with db.transaction(db_path) as c:
                        card = _create_pending_action(
                            c,
                            user_id,
                            "update_transaction",
                            payload,
                            {
                                "title": f"待确认修改流水 · {ledger['name']}",
                                "subtitle": f"原记录：{old_detail['date']} {ledger['currency']} {old_detail['amount']}",
                                "details": changes_desc or ["字段无实质变化"],
                            },
                        )
                    return {
                        "status": "pending_confirmation",
                        "action_id": card["action_id"],
                        "message": "已生成修改对比卡片，请等待用户点击确认。",
                    }, [card], False
                with db.transaction(db_path) as c:
                    res = _execute_action_payload(c, user_id, "update_transaction", payload)
                return {"status": "executed", "transaction": res["transaction"]}, res["cards"], True

            raise DomainError("action 仅支持 update 或 void")

        if name == "manage_taxonomy":
            target = str(args.get("target") or "")
            action = str(args.get("action") or "create")
            if target == "ledger" and action == "create":
                action_type = "create_ledger"
                payload = {"name": str(args.get("name") or "").strip(), "currency": str(args.get("currency") or "CNY").upper()}
                summary = {
                    "title": f"待确认新建账本 · {payload['name']}",
                    "subtitle": f"币种 {payload['currency']}",
                    "details": [],
                }
            elif target == "account" and action == "create":
                action_type = "create_account"
                ledger_id = str(args.get("ledger_id") or "").strip()
                payload = {
                    "ledger_id": ledger_id,
                    "name": str(args.get("name") or "").strip(),
                    "account_type": str(args.get("account_type") or "bank"),
                    "opening_balance": _normalize_money_str(args.get("opening_balance", "0.00"), signed=True, zero=True),
                    "external_key": f"agent-acc-{uuid4().hex[:12]}",
                }
                summary = {
                    "title": f"待确认新建资金账户 · {payload['name']}",
                    "subtitle": f"开户余额 {payload['opening_balance']}",
                    "details": [f"类型：{ACCOUNT_TYPE_LABELS.get(payload['account_type'], payload['account_type'])}"],
                }
            elif target == "category" and action == "create":
                action_type = "create_category"
                ledger_id = str(args.get("ledger_id") or "").strip()
                payload = {
                    "ledger_id": ledger_id,
                    "name": str(args.get("name") or "").strip(),
                    "category_kind": str(args.get("category_kind") or "expense"),
                    "icon": str(args.get("icon") or "tag"),
                    "external_key": f"agent-cat-{uuid4().hex[:12]}",
                }
                summary = {
                    "title": f"待确认新建分类 · {payload['name']}",
                    "subtitle": f"{KIND_LABELS.get(payload['category_kind'], payload['category_kind'])}分类",
                    "details": [f"图标：{payload['icon']}"],
                }
            elif target == "category" and action == "update_icon":
                action_type = "update_category_icon"
                payload = {
                    "ledger_id": str(args.get("ledger_id") or "").strip(),
                    "category_id": str(args.get("category_id") or "").strip(),
                    "icon": str(args.get("icon") or "tag"),
                }
                summary = {
                    "title": "待确认修改分类图标",
                    "subtitle": f"新图标：{payload['icon']}",
                    "details": [f"分类 ID：{payload['category_id']}", f"图标：{payload['icon']}"],
                }
            else:
                raise DomainError("不支持的分类/账本/账户管理组合")

            _dry_validate_action(db_path, user_id, action_type, payload)
            if _should_confirm(write_mode):
                with db.transaction(db_path) as c:
                    card = _create_pending_action(c, user_id, action_type, payload, summary)
                return {"status": "pending_confirmation", "action_id": card["action_id"], "message": "已生成待确认卡片。"}, [card], False
            with db.transaction(db_path) as c:
                res = _execute_action_payload(c, user_id, action_type, payload)
            return {"status": "executed", **res}, res.get("cards", []), True

        if name == "manage_recurring_bill":
            action = str(args.get("action") or "")
            ledger_id = str(args.get("ledger_id") or "").strip()
            if action == "create":
                action_type = "recurring_create"
                payload = {
                    "ledger_id": ledger_id,
                    "external_key": f"agent-rec-{uuid4().hex[:12]}",
                    "name": str(args.get("name") or "").strip(),
                    "amount": _normalize_money_str(args.get("amount")),
                    "account_id": str(args.get("account_id") or "").strip(),
                    "category_id": str(args.get("category_id") or "").strip(),
                    "first_due_date": str(args.get("first_due_date") or assets.today()),
                    "interval_unit": str(args.get("interval_unit") or "month"),
                    "interval_count": int(args.get("interval_count") or 1),
                }
                unit_label = INTERVAL_UNIT_LABELS.get(payload["interval_unit"], payload["interval_unit"])
                summary = {
                    "title": f"待确认新建周期账单 · {payload['name']}",
                    "subtitle": f"每 {payload['interval_count']} {unit_label} · {payload['amount']}",
                    "details": [f"首次扣款日：{payload['first_due_date']}"],
                }
            elif action == "update":
                action_type = "recurring_update"
                payload = {"ledger_id": ledger_id, "bill_id": str(args.get("bill_id") or "").strip()}
                for field in ("name", "amount", "account_id", "category_id", "active", "interval_unit", "interval_count"):
                    if field in args and args[field] is not None:
                        payload[field] = args[field]
                summary = {
                    "title": "待确认更新周期账单",
                    "subtitle": f"账单 {payload['bill_id'][:8]}",
                    "details": [_format_patch_detail(k, v) for k, v in payload.items() if k not in ("ledger_id", "bill_id")],
                }
            elif action == "confirm_entry":
                action_type = "recurring_confirm"
                payload = {
                    "ledger_id": ledger_id,
                    "bill_id": str(args.get("bill_id") or "").strip(),
                    "period": str(args.get("period") or "").strip(),
                    "paid_date": str(args.get("paid_date") or assets.today()),
                    "amount": _normalize_money_str(args.get("amount")),
                }
                summary = {
                    "title": "待确认周期账单扣款入账",
                    "subtitle": f"期次 {payload['period']} · 实扣 {payload['amount']}",
                    "details": [f"实扣日期：{payload['paid_date']}"],
                }
            else:
                raise DomainError("不支持的周期账单操作")

            _dry_validate_action(db_path, user_id, action_type, payload)
            if _should_confirm(write_mode):
                with db.transaction(db_path) as c:
                    card = _create_pending_action(c, user_id, action_type, payload, summary)
                return {"status": "pending_confirmation", "action_id": card["action_id"], "message": "已生成待确认卡片。"}, [card], False
            with db.transaction(db_path) as c:
                res = _execute_action_payload(c, user_id, action_type, payload)
            return {"status": "executed", **res}, res.get("cards", []), True

        if name == "manage_physical_asset":
            action = str(args.get("action") or "")
            if action == "create":
                action_type = "asset_create"
                payload = {
                    "item_id": f"asset-{uuid4().hex[:12]}",
                    "name": str(args.get("name") or "").strip(),
                    "category_id": str(args.get("category_id") or "other"),
                    "unit_price": _normalize_money_str(args.get("unit_price"), zero=True),
                    "quantity": int(args.get("quantity") or 1),
                    "purchase_date": str(args.get("purchase_date") or assets.today()),
                    "location": str(args.get("location") or ""),
                    "emoji": str(args.get("emoji") or ""),
                    "tags": list(args.get("tags") or []),
                    "note": str(args.get("note") or ""),
                }
                summary = {
                    "title": f"待确认新增实物资产 · {payload['name']}",
                    "subtitle": f"CNY {payload['unit_price']} × {payload['quantity']}",
                    "details": [f"购入日期：{payload['purchase_date']}", f"分类：{payload['category_id']}"],
                }
            elif action == "update":
                action_type = "asset_update"
                payload = {"item_id": str(args.get("item_id") or "").strip()}
                for field in ("name", "category_id", "unit_price", "quantity", "purchase_date", "location", "emoji", "tags", "note"):
                    if field in args and args[field] is not None:
                        payload[field] = args[field]
                summary = {
                    "title": "待确认更新实物资产",
                    "subtitle": f"物件 {payload['item_id']}",
                    "details": [_format_patch_detail(k, v) for k, v in payload.items() if k != "item_id"],
                }
            elif action == "change_status":
                action_type = "asset_change_status"
                payload = {"item_id": str(args.get("item_id") or "").strip(), "status": str(args.get("status") or "")}
                status_label = ASSET_STATUS_LABELS.get(payload["status"], payload["status"])
                summary = {
                    "title": "待确认变更实物资产状态",
                    "subtitle": f"{payload['item_id']} → {status_label}",
                    "details": [],
                }
            elif action == "add_valuation":
                action_type = "asset_add_valuation"
                payload = {
                    "item_id": str(args.get("item_id") or "").strip(),
                    "valuation_date": str(args.get("valuation_date") or assets.today()),
                    "valuation_amount": _normalize_money_str(args.get("valuation_amount"), zero=True),
                    "valuation_note": str(args.get("valuation_note") or ""),
                }
                summary = {
                    "title": "待确认登记实物估值",
                    "subtitle": f"CNY {payload['valuation_amount']}（{payload['valuation_date']}）",
                    "details": [f"物件 ID：{payload['item_id']}", f"备注：{payload['valuation_note'] or '无'}"],
                }
            else:
                raise DomainError("不支持的实物资产操作")

            _dry_validate_action(db_path, user_id, action_type, payload)
            if _should_confirm(write_mode):
                with db.transaction(db_path) as c:
                    card = _create_pending_action(c, user_id, action_type, payload, summary)
                return {"status": "pending_confirmation", "action_id": card["action_id"], "message": "已生成待确认卡片。"}, [card], False
            with db.transaction(db_path) as c:
                res = _execute_action_payload(c, user_id, action_type, payload)
            return {"status": "executed", **res}, res.get("cards", []), True

        if name == "web_search":
            res = agent_web.search_web(
                query=str(args.get("query") or ""),
                objective=str(args.get("objective") or ""),
                num_results=args.get("num_results", 5),
            )
            return res, [], False

        if name == "web_fetch":
            raw_urls = args.get("urls")
            if isinstance(raw_urls, str):
                raw_urls = [raw_urls]
            res = agent_web.fetch_webpage(
                urls=raw_urls if isinstance(raw_urls, list) else [],
                max_characters=args.get("max_characters", 8000),
                offset=args.get("offset", 0),
            )
            return res, [], False

        return {"error": f"未知工具：{name}"}, [], False
    except DomainError as exc:
        return {"error": exc.message}, [], False
    except ValueError as exc:
        return {"error": str(exc)}, [], False
    finally:
        db.audit_actor.reset(actor)
