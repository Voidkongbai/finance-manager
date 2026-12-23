"""iPhone 快捷指令联动接口：令牌管理、极速单轮识图记账、余额截图对齐与限时撤销。"""
from __future__ import annotations

import base64
from datetime import datetime
import hashlib
import json
import logging
import re
from typing import Annotated, Any
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import Field, field_validator
from starlette.concurrency import run_in_threadpool

from . import (
    accounts,
    agent_crypto,
    agent_llm,
    agent_prompts,
    agent_runtime,
    agent_tools,
    assets as physical_assets,
    db,
    security,
    service,
    shortcut_access,
)
from .models import DomainError, Input, display, iso_date, money, safe_text

logger = logging.getLogger("finance_manager.shortcut")

MAX_SHORTCUT_IMAGE_BYTES = 4 * 1024 * 1024
RATE_LIMIT_WINDOW_SECONDS = 60
RATE_LIMIT_MAX_CALLS = 10
DEDUPE_WINDOW_SECONDS = 300
UNDO_WINDOW_SECONDS = 600
RUN_RETENTION_SECONDS = 7 * 24 * 3600
AUTO_RECONCILE_MAX_DIFF_CENTS = 50_000  # 方案 A：单账户差额 ≤ 500.00 且高置信度自动对齐
MAX_CUSTOM_SKILL_CHARS = 3000
MAX_TOTAL_CUSTOM_SKILLS_CHARS = 6000

KIND_LABELS = {
    "expense": "支出",
    "income": "收入",
    "transfer": "转账",
    "repayment": "还款",
    "refund": "退款",
}

CURRENCY_SYMBOLS = {
    "CNY": "¥",
    "USD": "$",
    "EUR": "€",
    "GBP": "£",
    "JPY": "¥",
    "HKD": "HK$",
}

bearer = HTTPBearer(
    auto_error=False,
    scheme_name="ShortcutBearer",
    description="在网页「安全」页生成的 iPhone 快捷指令专用令牌（fm_shortcut_v1_*）。",
)
Credential = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]


class ShortcutTokenCreateIn(Input):
    name: str = Field(min_length=1, max_length=60)
    default_ledger_id: str | None = Field(default=None, max_length=80)
    _clean_name = field_validator("name")(safe_text)


class ShortcutUndoIn(Input):
    transaction_id: str = Field(min_length=1, max_length=80)
    reason: str = Field(default="iPhone 快捷指令撤销", max_length=200)
    _clean_reason = field_validator("reason")(safe_text)


def _currency_prefix(currency: str) -> str:
    return CURRENCY_SYMBOLS.get(currency.upper(), f"{currency.upper()} ")


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    text = (raw_text or "").strip()
    if not text:
        return None
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S | re.I)
    if fence:
        try:
            obj = json.loads(fence.group(1))
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return None


def _load_shortcut_skills(c, user_id: str) -> tuple[str, str, list[dict[str, str]]]:
    bookkeep_skill = agent_prompts.find_skill(c, user_id, "image-bookkeeping")
    reconcile_skill = agent_prompts.find_skill(c, user_id, "balance-reconciliation")
    bookkeep_text = (
        bookkeep_skill["instructions"]
        if bookkeep_skill
        else "识别图片中的实付金额、日期、账户关键词和收支分类关键词。"
    )
    reconcile_text = (
        reconcile_skill["instructions"]
        if reconcile_skill
        else "识别钱包/余额宝/银行 App 余额页截图中的各资金账户实际余额，按跨账本全局余额口径对齐。"
    )
    custom_skills: list[dict[str, str]] = []
    used_chars = 0
    for skill in agent_prompts.all_skills(c, user_id, enabled_only=True):
        if skill.get("builtin"):
            continue
        body = str(skill.get("instructions") or "").strip()
        if not body:
            continue
        if len(body) > MAX_CUSTOM_SKILL_CHARS:
            body = body[:MAX_CUSTOM_SKILL_CHARS] + "…"
        if used_chars + len(body) > MAX_TOTAL_CUSTOM_SKILLS_CHARS:
            remain = MAX_TOTAL_CUSTOM_SKILLS_CHARS - used_chars
            if remain < 120:
                break
            body = body[:remain] + "…"
        used_chars += len(body)
        custom_skills.append({
            "name": str(skill.get("name") or ""),
            "description": str(skill.get("description") or ""),
            "instructions": body,
        })
    return bookkeep_text, reconcile_text, custom_skills


def _build_shortcut_prompt(
    *,
    skill_instructions: str,
    reconcile_instructions: str,
    custom_skills: list[dict[str, str]],
    workspace: dict[str, Any],
    default_ledger: dict[str, Any],
    memories: list[dict[str, Any]],
    recent_examples: list[str],
    today_str: str,
    now_str: str,
    weekday_str: str,
    note: str,
) -> tuple[str, str]:
    ledgers_compact = []
    for book in workspace.get("ledgers") or []:
        cats = book.get("categories") or []
        ledgers_compact.append({
            "id": book["id"],
            "name": book["name"],
            "currency": book["currency"],
            "accounts": [
                {"id": a["id"], "name": a["name"], "type": a["type"]}
                for a in (book.get("accounts") or [])
            ],
            "expense_categories": [
                {"id": cat["id"], "name": cat["name"]}
                for cat in cats
                if cat.get("kind") == "expense"
            ],
            "income_categories": [
                {"id": cat["id"], "name": cat["name"]}
                for cat in cats
                if cat.get("kind") == "income"
            ],
        })

    global_balances_compact = []
    for grp in (workspace.get("global_balances") or {}).get("groups") or []:
        global_balances_compact.append({
            "currency": grp.get("currency"),
            "items": [
                {
                    "shared_account_id": it.get("id"),
                    "name": it.get("name"),
                    "type": it.get("type"),
                    "book_balance": it.get("balance"),
                }
                for it in (grp.get("items") or [])
            ],
        })

    memory_text = "\n".join(f"- [{m['category']}] {m['content']}" for m in memories) or "- 暂无"
    custom_skill_section = ""
    if custom_skills:
        blocks = [
            f"### {s['name']}（{s['description']}）\n{s['instructions']}"
            for s in custom_skills
        ]
        custom_skill_section = "\n\n## 用户自定义 Skills（同样生效）\n" + "\n\n".join(blocks)

    system_prompt = f"""你是「账与本」的 iPhone 快捷指令极速识图解析器，同时支持「交易截图记账（bookkeep）」与「账户余额页截图对齐（reconcile）」。
你必须严格按照以下规程与用户的真实词典，先判断截图属于哪种意图，再提取结构化数据，并**仅输出一个合法的 JSON 对象**（不要输出任何解释文字、前后缀或 Markdown 注释）。

## 规程 1：识图记账（image-bookkeeping）
{skill_instructions}

## 规程 2：账户余额对账补差（balance-reconciliation）
{reconcile_instructions}{custom_skill_section}

## 用户长期记忆
{memory_text}

## 输出 JSON Schema（必须严格遵守）
{{
  "intent": "bookkeep" | "reconcile",
  "is_bill": true,
  "confidence": "high" | "medium" | "low",
  "reason": "简短中文原因；若 is_bill 为 false 或 confidence 非 high 时必须说明具体疑问",
  "ledger_id": "目标账本真实 id（未明确提及专项账本时默认使用默认账本 id）",
  "items": [
    {{
      "kind": "expense" | "income" | "transfer" | "repayment",
      "date": "YYYY-MM-DD",
      "occurred_time": "HH:MM（24小时制精确到分钟，如截图含秒 14:46:23 则截断为 14:46；若截图无具体时间且日期为今日，填入当前北京时间 HH:MM；历史日期且无时间则为 null）",
      "amount": "精确两位小数字符串，例如 18.50",
      "source_account_id": "真实资金账户 id 或 null",
      "destination_account_id": "真实资金账户 id 或 null",
      "category_id": "真实分类 id 或 null（expense/income 必填，transfer/repayment 必须为 null）",
      "memo": "简洁中文备注（商户名 + 核心商品/用途，不要照抄长订单号）"
    }}
  ],
  "reconciliations": [
    {{
      "account_id": "真实资金账户 id（取自词典 accounts[].id）",
      "actual_balance": "精确两位小数字符串（储蓄/现金/零钱/余额宝为非负数如 350.00；信用卡/花呗待还欠款必须为负数如 -320.50）",
      "scope": "global",
      "date": "YYYY-MM-DD（默认今日）",
      "category_id": "可选补差分类 id 或 null（留空则由后端自动匹配补差/调整/其他分类）",
      "memo": "可选简短中文说明（如 微信钱包截屏对齐）"
    }}
  ]
}}

## 关键约束
1. **意图分流**：
   - 支付成功/收款详情/消费账单/小票 → `intent = "bookkeep"`，填写 `items`，`reconciliations` 设为 `[]`。
   - 微信钱包、支付宝余额/余额宝/花呗、各家银行 App 账户余额页 → `intent = "reconcile"`，填写 `reconciliations`（单图可见多个匹配账户时可一次填多条），`items` 设为 `[]`，`is_bill` 设为 `true`。
   - 若既不是账单也不是账户余额页、无清晰金额或关键信息被遮挡 → `is_bill = false`，`items = []`，`reconciliations = []`，并在 `reason` 中简短说明。
2. 所有 `ledger_id`、`account_id`、`source_account_id`、`destination_account_id`、`category_id` 必须严格取自下方词典中的真实 `id`，绝不可编造。
3. 记账金额必须取「实付净额」（排除优惠券、满减、红包、医保统筹），且为正数两位小数字符串；对账金额严禁把「钱包总资产 / 理财总资产 / 信用卡可用额度」误填为单账户余额，信用卡/花呗待还欠款必须带负号。
4. 微信零钱通/微信零钱/支付宝余额宝/花呗/各银行储蓄卡与信用卡尾号，务必严格按账户关键词匹配；无法确定付款方式或无法区分同银行多张卡时，将 `confidence` 设为 `"medium"` 并在 `reason` 中说明。
5. 支出/收入分类务必按「具体商品明细 > 商户主营业务 > 平台标签」匹配词典中最贴近的真实分类。"""

    user_lines = [
        f"当前时间（北京时间 UTC+8）：{now_str}（{weekday_str}），今日日期：{today_str}",
        f"默认目标账本：{default_ledger['name']}（id={default_ledger['id']}, currency={default_ledger['currency']}）",
    ]
    if note:
        user_lines.append(f"用户附加备注：{note}")
    if recent_examples:
        user_lines.append("用户近期真实记账样本（请参考其中的账本选择、分类归属与备注风格）：")
        user_lines.extend(recent_examples)
    if global_balances_compact:
        user_lines.append("当前各资金账户跨账本全局账面余额参考（对账时用于核对账户与币种，差额由后端精确计算）：")
        user_lines.append(json.dumps(global_balances_compact, ensure_ascii=False))
    user_lines.append("用户真实账本、账户与分类词典 JSON：")
    user_lines.append(json.dumps(ledgers_compact, ensure_ascii=False))
    user_lines.append("请解析附带图片并仅输出 JSON 对象。")
    return system_prompt, "\n".join(user_lines)


def _resolve_account_id(raw: Any, ledger_accounts: list[dict[str, Any]]) -> tuple[str | None, bool]:
    val = str(raw or "").strip()
    if not val:
        return None, True
    for a in ledger_accounts:
        if val == a["id"] or val == a.get("shared_account_id"):
            return a["id"], True
    lower = val.lower()
    for a in ledger_accounts:
        if a["name"].strip().lower() == lower:
            return a["id"], True
    return None, False


def _resolve_category_id(raw: Any, kind: str, categories: list[dict[str, Any]]) -> tuple[str | None, bool]:
    if kind not in ("expense", "income"):
        return None, True
    val = str(raw or "").strip()
    pool = [cat for cat in categories if cat.get("kind") == kind]
    if not val:
        return None, False
    for cat in pool:
        if cat["id"] == val:
            return cat["id"], True
    lower = val.lower()
    for cat in pool:
        if cat["name"].strip().lower() == lower:
            return cat["id"], True
    return None, False


def _load_recent_habit_examples(c, user_id: str, limit: int = 25) -> list[str]:
    rows = c.execute(
        """SELECT l.name AS ledger_name, t.date, tt.occurred_time, t.kind, t.amount_cents, t.memo,
                  cat.name AS category_name,
                  sa.name AS src_name, da.name AS dst_name
           FROM transactions t
           JOIN ledgers l ON l.id = t.ledger_id
           LEFT JOIN transaction_times tt ON tt.transaction_id = t.id
           LEFT JOIN categories cat ON cat.id = t.category_id AND cat.ledger_id = t.ledger_id
           LEFT JOIN accounts sa ON sa.id = t.source_account_id AND sa.ledger_id = t.ledger_id
           LEFT JOIN accounts da ON da.id = t.destination_account_id AND da.ledger_id = t.ledger_id
           WHERE l.owner_user_id=? AND t.status='active'
           ORDER BY t.date DESC, COALESCE(tt.occurred_time, '') DESC, t.created_at DESC, t.id DESC
           LIMIT ?""",
        (user_id, limit),
    ).fetchall()
    lines: list[str] = []
    for r in rows:
        kind_zh = KIND_LABELS.get(r["kind"], r["kind"])
        acc_text = agent_tools._describe_accounts(r["kind"], r["src_name"], r["dst_name"])
        dt_text = f"{r['date']} {r['occurred_time']}" if r["occurred_time"] else r["date"]
        parts = [r["ledger_name"], dt_text, kind_zh]
        if r["category_name"]:
            parts.append(r["category_name"])
        if acc_text:
            parts.append(acc_text)
        parts.append(display(r["amount_cents"]))
        if r["memo"]:
            parts.append(r["memo"][:40])
        lines.append("- " + " | ".join(parts))
    return lines


def _minutes_of_day(hhmm: str | None) -> int | None:
    if not hhmm or len(hhmm) != 5 or hhmm[2] != ":":
        return None
    try:
        return int(hhmm[:2]) * 60 + int(hhmm[3:])
    except ValueError:
        return None


def _shared_account_id(c, account_id: str | None) -> str | None:
    if not account_id:
        return None
    row = c.execute(
        "SELECT shared_account_id FROM account_links WHERE account_id=?",
        (account_id,),
    ).fetchone()
    return row["shared_account_id"] if row else account_id


def _find_existing_duplicate_ledger(
    c, user_id: str, target_ledger: dict[str, Any], item: dict[str, Any]
) -> str | None:
    """在用户全部同币种账本中查找同日、同类型、同金额（且账户与精确到分钟的时间不冲突）的疑似重复有效流水。"""
    amount_cents = money(item["amount"])
    rows = c.execute(
        """SELECT t.id, l.name AS ledger_name, tt.occurred_time,
                  sl.shared_account_id AS src_shared, t.source_account_id,
                  dl.shared_account_id AS dst_shared, t.destination_account_id
           FROM transactions t
           JOIN ledgers l ON l.id = t.ledger_id
           LEFT JOIN transaction_times tt ON tt.transaction_id = t.id
           LEFT JOIN account_links sl ON sl.account_id = t.source_account_id
           LEFT JOIN account_links dl ON dl.account_id = t.destination_account_id
           WHERE l.owner_user_id=? AND l.currency=? AND t.status='active'
             AND t.date=? AND t.kind=? AND t.amount_cents=?
           ORDER BY (t.ledger_id = ?) DESC, t.created_at DESC
           LIMIT 12""",
        (user_id, target_ledger["currency"], item["date"], item["kind"], amount_cents, target_ledger["id"]),
    ).fetchall()
    if not rows:
        return None
    src_shared = _shared_account_id(c, item.get("source_account_id"))
    dst_shared = _shared_account_id(c, item.get("destination_account_id"))
    new_mins = _minutes_of_day(item.get("occurred_time"))
    for row in rows:
        row_src = row["src_shared"] or row["source_account_id"]
        row_dst = row["dst_shared"] or row["destination_account_id"]
        src_match = (not src_shared) or (not row_src) or (row_src == src_shared)
        dst_match = (not dst_shared) or (not row_dst) or (row_dst == dst_shared)
        if not (src_match and dst_match):
            continue
        row_mins = _minutes_of_day(row["occurred_time"])
        # 双方都有精确到分钟的时间时，仅在 ±1 分钟内视为疑似重复；明确不同时间段则放行
        if new_mins is not None and row_mins is not None and abs(new_mins - row_mins) > 1:
            continue
        return str(row["ledger_name"])
    return None


def _format_single_summary(ledger: dict[str, Any], tx_view: dict[str, Any]) -> tuple[str, str]:
    kind_zh = KIND_LABELS.get(tx_view["kind"], tx_view["kind"])
    sym = _currency_prefix(ledger["currency"])
    cat_part = f"（{tx_view['category_name']}）" if tx_view.get("category_name") else ""
    summary = f"已记账 · {kind_zh} {sym}{tx_view['amount']}{cat_part}"
    parts = [ledger["name"]]
    if tx_view.get("account_name"):
        parts.append(tx_view["account_name"])
    if tx_view.get("memo"):
        parts.append(tx_view["memo"])
    dt_text = f"{tx_view['date']} {tx_view['occurred_time']}" if tx_view.get("occurred_time") else tx_view["date"]
    parts.append(dt_text)
    return summary, " · ".join(parts)


def _format_tx_view(
    ledger: dict[str, Any],
    item: dict[str, Any],
    acc_map: dict[str, str],
    cat_map: dict[str, dict[str, Any]],
    tx_id: str = "",
) -> dict[str, Any]:
    src_name = acc_map.get(item.get("source_account_id") or "")
    dst_name = acc_map.get(item.get("destination_account_id") or "")
    cat = cat_map.get(item.get("category_id") or "")
    return {
        "transaction_id": tx_id or item.get("id") or "",
        "ledger_id": ledger["id"],
        "ledger_name": ledger["name"],
        "kind": item["kind"],
        "kind_label": KIND_LABELS.get(item["kind"], item["kind"]),
        "date": item["date"],
        "occurred_time": item.get("occurred_time") or None,
        "amount": item["amount"],
        "currency": ledger["currency"],
        "account_name": agent_tools._describe_accounts(item["kind"], src_name, dst_name),
        "category_name": cat["name"] if cat else "",
        "memo": item.get("memo") or "",
    }


def _record_shortcut_run(
    path: str,
    *,
    token_id: str,
    user_id: str,
    image_sha256: str,
    status: str,
    response_payload: dict[str, Any],
    transaction_id: str | None = None,
    ledger_id: str | None = None,
) -> None:
    now_ts = security.timestamp()
    with db.transaction(path) as c:
        c.execute("DELETE FROM shortcut_runs WHERE created_at<=?", (now_ts - RUN_RETENTION_SECONDS,))
        c.execute(
            """INSERT INTO shortcut_runs
               (id,token_id,user_id,image_sha256,status,response_json,transaction_id,ledger_id,created_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                str(uuid4()),
                token_id,
                user_id,
                image_sha256,
                status,
                json.dumps(response_payload, ensure_ascii=False),
                transaction_id,
                ledger_id,
                now_ts,
            ),
        )


def _post_pending_cards_to_agent_session(
    path: str,
    *,
    user_id: str,
    cards: list[dict[str, Any]],
    content: str,
) -> None:
    if not cards:
        return
    with db.transaction(path) as c:
        agent_runtime._ensure_session_row(c, user_id)
        ts = db.now()
        cur = c.execute(
            "INSERT INTO agent_messages(user_id,role,content,cards_json,token_estimate,compacted,created_at) "
            "VALUES(?,?,?,?,?,0,?)",
            (
                user_id,
                "assistant",
                content,
                json.dumps(cards, ensure_ascii=False),
                agent_runtime.estimate_tokens(content),
                ts,
            ),
        )
        msg_id = cur.lastrowid
        for card in cards:
            if card.get("action_id"):
                c.execute(
                    "UPDATE agent_pending_actions SET message_id=? WHERE id=? AND user_id=?",
                    (msg_id, card["action_id"], user_id),
                )
        c.execute("UPDATE agent_sessions SET updated_at=? WHERE user_id=?", (ts, user_id))


def _post_pending_card_to_agent_session(
    path: str,
    *,
    user_id: str,
    card: dict[str, Any],
    reasons: list[str],
    count: int,
) -> None:
    reason_text = "、".join(reasons) if reasons else "需要人工核对"
    content = (
        f"收到来自 **iPhone 快捷指令**的截图记账请求（共 {count} 笔，{reason_text}），"
        "已生成待确认预览卡片，请核对后点击下方「确认执行」："
    )
    _post_pending_cards_to_agent_session(path, user_id=user_id, cards=[card], content=content)


def management_router(path: str, authorize):
    """网页会话认证的快捷指令令牌管理接口（供「安全」页调用）。"""
    api = APIRouter(prefix="/api/auth/shortcut-tokens", tags=["快捷指令"], dependencies=[Depends(authorize)])

    @api.get("")
    def get_tokens(request: Request):
        return {"items": shortcut_access.list_tokens(path, request.state.user["id"])}

    @api.post("", status_code=201)
    def issue_token(request: Request, data: ShortcutTokenCreateIn):
        return shortcut_access.create_token(path, request.state.user["id"], data.name, data.default_ledger_id)

    @api.delete("/{token_id}")
    def delete_token(request: Request, token_id: str):
        return shortcut_access.revoke_token(path, request.state.user["id"], token_id)

    return api


def shortcut_router(path: str):
    """Bearer 令牌认证的 iPhone 快捷指令专用接口。"""

    async def require_shortcut(request: Request, credentials: Credential):
        token = credentials.credentials if credentials and len(request.headers.getlist("authorization")) == 1 else None
        grant = await run_in_threadpool(shortcut_access.authenticate_token, path, token)
        request.state.shortcut = grant
        actor = db.audit_actor.set(grant["user_id"])
        try:
            yield grant
        finally:
            db.audit_actor.reset(actor)

    api = APIRouter(
        prefix=shortcut_access.API_PREFIX,
        tags=["快捷指令"],
        dependencies=[Depends(require_shortcut)],
    )

    @api.get("/ping")
    async def ping(request: Request):
        grant = request.state.shortcut
        def _status():
            env_cfg = agent_crypto.load_server_llm_defaults()
            with db.reading(path) as c:
                row = c.execute("SELECT model FROM agent_configs WHERE user_id=?", (grant["user_id"],)).fetchone()
                default_book = None
                if grant.get("default_ledger_id"):
                    b = c.execute(
                        "SELECT id,name,currency FROM ledgers WHERE id=? AND owner_user_id=?",
                        (grant["default_ledger_id"], grant["user_id"]),
                    ).fetchone()
                    default_book = dict(b) if b else None
                if default_book is None:
                    b = c.execute(
                        "SELECT id,name,currency FROM ledgers WHERE owner_user_id=? ORDER BY created_at,id LIMIT 1",
                        (grant["user_id"],),
                    ).fetchone()
                    default_book = dict(b) if b else None
            effective_model = (
                str(env_cfg.get("shortcut_model") or "").strip()
                or (str(row["model"] or "").strip() if row else "")
                or str(env_cfg.get("model") or "").strip()
            )
            return {
                "ok": True,
                "token_name": grant["name"],
                "username": grant["username"],
                "default_ledger": default_book,
                "llm_ready": bool(env_cfg["available"] and effective_model),
                "model": effective_model,
            }

        return await run_in_threadpool(_status)

    @api.post("/bookkeep")
    async def bookkeep(
        request: Request,
        image: UploadFile = File(...),
        note: str = Form(default=""),
        ledger_id: str = Form(default=""),
        dry_run: bool = Form(default=False),
    ):
        grant = request.state.shortcut
        user_id = grant["user_id"]
        token_id = grant["token_id"]
        cleaned_note = (note or "").strip()[:500]
        requested_ledger_id = (ledger_id or "").strip()

        try:
            raw_bytes = await run_in_threadpool(image.file.read, MAX_SHORTCUT_IMAGE_BYTES + 1)
        finally:
            await run_in_threadpool(image.file.close)

        if not raw_bytes:
            raise DomainError("请上传非空图片文件")
        if len(raw_bytes) > MAX_SHORTCUT_IMAGE_BYTES:
            raise DomainError("图片超过 4MB 限制，请在快捷指令中先缩放宽度并转为 JPEG 后上传", 413)
        detected_mime = agent_runtime._detect_image_mime(raw_bytes)
        if detected_mime is None:
            raise DomainError("仅支持 JPG、PNG、WebP、GIF 格式的截图图片")

        image_sha = hashlib.sha256(raw_bytes).hexdigest()

        # 1. 速率限制与 5 分钟相同截图防重检查
        def _check_rate_and_dedupe():
            now_ts = security.timestamp()
            with db.reading(path) as c:
                recent_calls = c.execute(
                    "SELECT COUNT(*) FROM shortcut_runs WHERE token_id=? AND created_at>?",
                    (token_id, now_ts - RATE_LIMIT_WINDOW_SECONDS),
                ).fetchone()[0]
                if recent_calls >= RATE_LIMIT_MAX_CALLS:
                    raise HTTPException(
                        429,
                        "快捷指令调用过于频繁，请稍后再试",
                        headers={"Retry-After": str(RATE_LIMIT_WINDOW_SECONDS)},
                    )
                if not dry_run and not cleaned_note:
                    prev = c.execute(
                        """SELECT status, response_json FROM shortcut_runs
                           WHERE user_id=? AND image_sha256=? AND created_at>? AND status IN ('recorded','need_confirm')
                           ORDER BY created_at DESC LIMIT 1""",
                        (user_id, image_sha, now_ts - DEDUPE_WINDOW_SECONDS),
                    ).fetchone()
                    if prev:
                        try:
                            cached = json.loads(prev["response_json"])
                            if isinstance(cached, dict):
                                cached["duplicate_skipped"] = True
                                old_sum = str(cached.get("summary") or "")
                                if old_sum and not old_sum.startswith("已跳过重复截图"):
                                    cached["summary"] = f"已跳过重复截图 · {old_sum}"
                                return cached
                        except Exception:
                            pass
            return None

        cached_dup = await run_in_threadpool(_check_rate_and_dedupe)
        if cached_dup is not None:
            return cached_dup

        # 2. 加载模型配置与工作区上下文
        def _load_context():
            cfg = agent_runtime.load_decrypted_config(path, user_id)
            env_cfg = agent_crypto.load_server_llm_defaults()
            shortcut_model = str(env_cfg.get("shortcut_model") or "").strip()
            if shortcut_model:
                cfg["model"] = shortcut_model

            workspace, _, _ = agent_tools.dispatch_tool(path, user_id, "smart", "get_workspace_context", {})
            books = workspace.get("ledgers") or []
            if not books:
                raise DomainError("当前账号尚未创建任何账本，请先在网页端创建账本")

            books_by_id = {b["id"]: b for b in books}
            default_book = None
            if requested_ledger_id:
                default_book = books_by_id.get(requested_ledger_id)
                if default_book is None:
                    raise DomainError("指定的目标账本不存在或无权访问", 404)
            elif grant.get("default_ledger_id") and grant["default_ledger_id"] in books_by_id:
                default_book = books_by_id[grant["default_ledger_id"]]
            else:
                default_book = books[0]

            with db.reading(path) as c:
                memories = [
                    dict(r)
                    for r in c.execute(
                        "SELECT id,category,content FROM agent_memories WHERE user_id=? ORDER BY updated_at DESC",
                        (user_id,),
                    )
                ]
                skill_text, reconcile_text, custom_skills = _load_shortcut_skills(c, user_id)
                recent_examples = _load_recent_habit_examples(c, user_id, limit=25)
            return (
                cfg,
                workspace,
                books_by_id,
                default_book,
                memories,
                skill_text,
                reconcile_text,
                custom_skills,
                recent_examples,
            )

        (
            cfg,
            workspace,
            books_by_id,
            default_book,
            memories,
            skill_text,
            reconcile_text,
            custom_skills,
            recent_examples,
        ) = await run_in_threadpool(_load_context)

        now_cn = datetime.now(physical_assets.SHANGHAI)
        today_str = now_cn.strftime("%Y-%m-%d")
        now_str = now_cn.strftime("%Y-%m-%d %H:%M:%S")
        weekday_str = agent_prompts.WEEKDAYS_ZH[now_cn.weekday()]
        system_prompt, user_text = _build_shortcut_prompt(
            skill_instructions=skill_text,
            reconcile_instructions=reconcile_text,
            custom_skills=custom_skills,
            workspace=workspace,
            default_ledger=default_book,
            memories=memories,
            recent_examples=recent_examples,
            today_str=today_str,
            now_str=now_str,
            weekday_str=weekday_str,
            note=cleaned_note,
        )
        img_payload = {
            "media_type": detected_mime,
            "data": base64.b64encode(raw_bytes).decode("ascii"),
            "name": (image.filename or "screenshot")[:120],
        }

        # 3. 单轮多模态 LLM 识别
        try:
            effort = str(cfg.get("reasoning_effort") or "")
            res = await agent_llm.complete_text(
                base_url=cfg["base_url"],
                api_key=cfg["api_key"],
                model=cfg["model"],
                system_prompt=system_prompt,
                messages=[{"role": "user", "content": user_text, "images": [img_payload]}],
                api_format=cfg["api_format"],
                use_proxy=cfg["use_proxy"],
                temperature=0.1,
                max_tokens=2400 if effort in ("low", "medium", "high") else 1800,
                reasoning_effort=effort,
            )
        except DomainError as exc:
            logger.warning("快捷指令识图调用模型失败 user=%s: %s", grant["username"], exc.message)
            return JSONResponse(
                {
                    "ok": False,
                    "status": "llm_error",
                    "summary": "模型识图失败",
                    "detail": exc.message,
                    "duplicate_skipped": False,
                    "transactions": [],
                },
                status_code=exc.status,
            )
        raw_reply = (res.get("text") or "").strip()
        parsed = _extract_json_object(raw_reply)
        if not parsed:
            logger.warning("快捷指令识图未返回有效 JSON user=%s reply=%s", grant["username"], raw_reply[:240])
            fail_payload = {
                "ok": False,
                "status": "parse_error",
                "summary": "识图结果解析失败",
                "detail": "模型未返回结构化账单数据，请重新截图或检查多模态模型配置",
                "duplicate_skipped": False,
                "transactions": [],
            }
            if not dry_run:
                await run_in_threadpool(
                    _record_shortcut_run,
                    path,
                    token_id=token_id,
                    user_id=user_id,
                    image_sha256=image_sha,
                    status="parse_error",
                    response_payload=fail_payload,
                )
            return fail_payload

        is_bill = bool(parsed.get("is_bill", True))
        raw_items = parsed.get("items") or []
        raw_reconciliations = parsed.get("reconciliations") or []
        raw_intent = str(parsed.get("intent") or "").strip().lower()
        if raw_intent not in ("bookkeep", "reconcile"):
            raw_intent = "reconcile" if (isinstance(raw_reconciliations, list) and raw_reconciliations) else "bookkeep"
        reason = str(parsed.get("reason") or "").strip()
        confidence = str(parsed.get("confidence") or "medium").strip().lower()
        if confidence not in ("high", "medium", "low"):
            confidence = "medium"

        chosen_ledger_id = str(parsed.get("ledger_id") or "").strip()
        target_book = books_by_id.get(chosen_ledger_id) or default_book
        target_ledger_id = target_book["id"]
        ledger_accounts = target_book.get("accounts") or []
        ledger_categories = target_book.get("categories") or []

        if raw_intent == "reconcile":
            if not is_bill or not isinstance(raw_reconciliations, list) or not raw_reconciliations:
                not_rec_payload = {
                    "ok": False,
                    "status": "not_a_bill",
                    "summary": "未识别到可对齐的账户余额",
                    "detail": reason or "请确认截图包含清晰的账户名称与余额金额",
                    "duplicate_skipped": False,
                    "transactions": [],
                    "reconciliations": [],
                }
                if not dry_run:
                    await run_in_threadpool(
                        _record_shortcut_run,
                        path,
                        token_id=token_id,
                        user_id=user_id,
                        image_sha256=image_sha,
                        status="not_a_bill",
                        response_payload=not_rec_payload,
                    )
                return not_rec_payload

            def _inspect_and_reconcile():
                sym = _currency_prefix(target_book["currency"])
                reconcile_confirm_reasons: list[str] = []
                if confidence != "high":
                    reconcile_confirm_reasons.append(reason or "识别置信度非高")

                prepared: list[dict[str, Any]] = []
                seen_shared_ids: set[str] = set()
                unmatched_count = 0

                with db.reading(path) as c:
                    acc_map = agent_tools._account_names_map(c, target_ledger_id)
                    cat_map = agent_tools._category_names_map(c, target_ledger_id)
                    for raw in raw_reconciliations[:10]:
                        if not isinstance(raw, dict):
                            continue
                        acc_id, acc_ok = _resolve_account_id(raw.get("account_id"), ledger_accounts)
                        if not acc_ok or not acc_id:
                            unmatched_count += 1
                            continue
                        resolved = accounts.resolve(c, target_ledger_id, acc_id)
                        if resolved["id"] in seen_shared_ids:
                            continue
                        seen_shared_ids.add(resolved["id"])

                        try:
                            actual_str = agent_tools._normalize_money_str(
                                raw.get("actual_balance"), signed=True, zero=True
                            )
                            actual_cents = money(actual_str, signed=True, zero=True)
                        except DomainError as exc:
                            return {
                                "ok": False,
                                "status": "invalid_bill",
                                "summary": "余额识别校验未通过",
                                "detail": exc.message,
                                "duplicate_skipped": False,
                                "transactions": [],
                                "reconciliations": [],
                            }

                        scope = "ledger" if str(raw.get("scope") or "").strip().lower() == "ledger" else "global"
                        raw_date = str(raw.get("date") or today_str).strip()
                        try:
                            day = iso_date(raw_date)
                        except ValueError:
                            day = today_str

                        if scope == "global":
                            groups = accounts.balance_groups(c, user_id, day)["groups"]
                            book_str = None
                            for grp in groups:
                                if grp["currency"] == target_book["currency"]:
                                    for it in grp["items"]:
                                        if it["id"] == resolved["id"]:
                                            book_str = it["balance"]
                                            break
                            if book_str is None:
                                unmatched_count += 1
                                continue
                        else:
                            lbal = accounts.ledger_balances(c, target_ledger_id, day)
                            book_str = display(resolved["opening_cents"])
                            for it in lbal["items"]:
                                if it["shared_account_id"] == resolved["id"]:
                                    book_str = it["balance"]
                                    break

                        book_cents = money(book_str, signed=True, zero=True)
                        diff_cents = actual_cents - book_cents

                        if resolved.get("type") == "credit" and actual_cents > 0:
                            warn = f"信用卡「{resolved['name']}」识别为正余额，请确认是否为待还欠款"
                            if warn not in reconcile_confirm_reasons:
                                reconcile_confirm_reasons.append(warn)

                        if abs(diff_cents) > AUTO_RECONCILE_MAX_DIFF_CENTS:
                            over_msg = f"差额超过 {sym}500.00 自动直落上限"
                            if over_msg not in reconcile_confirm_reasons:
                                reconcile_confirm_reasons.append(over_msg)

                        cat_id: str | None = None
                        if diff_cents != 0:
                            adj_kind = "income" if diff_cents > 0 else "expense"
                            resolved_cat, cat_ok = _resolve_category_id(
                                raw.get("category_id"), adj_kind, ledger_categories
                            )
                            if cat_ok and resolved_cat:
                                cat_id = resolved_cat

                        memo = str(raw.get("memo") or "").strip() or (
                            f"快捷指令对账补差：{resolved['name']}（账面 {book_str} → 实际 {actual_str}）"
                        )
                        prepared.append({
                            "account_id": resolved["id"],
                            "account_name": resolved["name"],
                            "account_type": resolved.get("type") or "bank",
                            "scope": scope,
                            "date": day,
                            "book_balance": book_str,
                            "actual_balance": actual_str,
                            "diff": display(diff_cents),
                            "diff_cents": diff_cents,
                            "category_id": cat_id,
                            "memo": memo,
                        })

                if unmatched_count > 0:
                    reconcile_confirm_reasons.append("部分账户未能自动匹配，请核对")

                if not prepared:
                    return {
                        "ok": False,
                        "status": "need_manual",
                        "summary": "未匹配到对应资金账户",
                        "detail": reason or "未能从截图中匹配到词典内的资金账户，请在网页端 AI 助手发图对账",
                        "duplicate_skipped": False,
                        "transactions": [],
                        "reconciliations": [],
                    }

                diff_entries = [p for p in prepared if p["diff_cents"] != 0]
                balanced_entries = [p for p in prepared if p["diff_cents"] == 0]

                def _signed_diff(cents: int) -> str:
                    return f"+{display(cents)}" if cents > 0 else display(cents)

                reconcile_views = [
                    {
                        "account_id": p["account_id"],
                        "account_name": p["account_name"],
                        "currency": target_book["currency"],
                        "book_balance": p["book_balance"],
                        "actual_balance": p["actual_balance"],
                        "diff": p["diff"],
                        "already_balanced": p["diff_cents"] == 0,
                    }
                    for p in prepared
                ]

                # 全部账户本就一致且无告警：无需补差
                if not diff_entries and not reconcile_confirm_reasons:
                    if len(balanced_entries) == 1:
                        only = balanced_entries[0]
                        summary = f"已核对一致 · {only['account_name']} {sym}{only['actual_balance']}（无需补差）"
                        detail = f"{target_book['name']} · 账面与实际均为 {only['actual_balance']}"
                    else:
                        summary = f"已核对一致（{len(balanced_entries)} 个账户 · 无需补差）"
                        detail = "；".join(f"{b['account_name']} {sym}{b['actual_balance']}" for b in balanced_entries)
                    payload = {
                        "ok": True,
                        "status": "reconciled",
                        "intent": "reconcile",
                        "summary": summary,
                        "detail": detail,
                        "confidence": confidence,
                        "duplicate_warning": False,
                        "duplicate_skipped": False,
                        "transactions": [],
                        "reconciliations": reconcile_views,
                    }
                    if not dry_run:
                        _record_shortcut_run(
                            path,
                            token_id=token_id,
                            user_id=user_id,
                            image_sha256=image_sha,
                            status="reconciled",
                            response_payload=payload,
                            ledger_id=target_ledger_id,
                        )
                    return payload

                if dry_run:
                    parts = [
                        f"{p['account_name']} {p['book_balance']}→{p['actual_balance']}({_signed_diff(p['diff_cents'])})"
                        for p in prepared
                    ]
                    return {
                        "ok": True,
                        "status": "dry_run",
                        "intent": "reconcile",
                        "summary": f"测试识别余额对齐（{len(prepared)} 个账户 · 未入账）",
                        "detail": "；".join(parts),
                        "confidence": confidence,
                        "duplicate_warning": False,
                        "duplicate_skipped": False,
                        "transactions": [],
                        "reconciliations": reconcile_views,
                    }

                # 方案 A：高置信度、无账户/正负号告警且每笔差额 ≤ ¥500 时自动补差入账；否则转待确认卡片
                needs_confirm = (confidence != "high") or bool(reconcile_confirm_reasons)
                if needs_confirm and diff_entries:
                    created_cards: list[dict[str, Any]] = []
                    action_ids: list[str] = []
                    for p in diff_entries:
                        tool_args: dict[str, Any] = {
                            "ledger_id": target_ledger_id,
                            "account_id": p["account_id"],
                            "actual_balance": p["actual_balance"],
                            "scope": p["scope"],
                            "date": p["date"],
                            "memo": p["memo"],
                        }
                        if p["category_id"]:
                            tool_args["category_id"] = p["category_id"]
                        tool_res, cards, _ = agent_tools.dispatch_tool(
                            path,
                            user_id,
                            "confirm_all",
                            "reconcile_account_balance",
                            tool_args,
                        )
                        if isinstance(tool_res, dict) and tool_res.get("error"):
                            raise DomainError(str(tool_res["error"]))
                        if cards:
                            created_cards.extend(cards)
                            action_ids.append(cards[0]["action_id"])

                    reason_str = "、".join(reconcile_confirm_reasons) or "需人工确认"
                    msg_content = (
                        f"收到来自 **iPhone 快捷指令**的余额对齐请求（涉及 {len(diff_entries)} 个待补差账户，{reason_str}），"
                        "已生成待确认补差卡片，请核对后点击下方「确认执行」："
                    )
                    _post_pending_cards_to_agent_session(
                        path,
                        user_id=user_id,
                        cards=created_cards,
                        content=msg_content,
                    )
                    if len(diff_entries) == 1:
                        only = diff_entries[0]
                        summary = (
                            f"需确认余额对齐 · {only['account_name']} "
                            f"{sym}{only['book_balance']} → {sym}{only['actual_balance']}"
                        )
                    else:
                        summary = f"需确认余额对齐（{len(diff_entries)} 个账户）"
                    detail_parts = [
                        f"{p['account_name']} {_signed_diff(p['diff_cents'])}"
                        for p in diff_entries
                    ]
                    payload = {
                        "ok": True,
                        "status": "need_confirm",
                        "intent": "reconcile",
                        "action_id": action_ids[0] if action_ids else "",
                        "action_ids": action_ids,
                        "summary": summary,
                        "detail": f"请打开「账与本」AI 助手核对确认（{reason_str}；{'、'.join(detail_parts)}）",
                        "confidence": confidence,
                        "duplicate_warning": False,
                        "duplicate_skipped": False,
                        "transactions": [],
                        "reconciliations": reconcile_views,
                    }
                    _record_shortcut_run(
                        path,
                        token_id=token_id,
                        user_id=user_id,
                        image_sha256=image_sha,
                        status="need_confirm",
                        response_payload=payload,
                        ledger_id=target_ledger_id,
                    )
                    return payload

                if not diff_entries:
                    # 无差额但有告警（例如识别度低且恰好相等、或另有未匹配账户）
                    reason_str = "、".join(reconcile_confirm_reasons)
                    return {
                        "ok": True,
                        "status": "reconciled",
                        "intent": "reconcile",
                        "summary": f"已核对 {len(balanced_entries)} 个账户一致（{reason_str}）",
                        "detail": "；".join(f"{b['account_name']} {sym}{b['actual_balance']}" for b in balanced_entries),
                        "confidence": confidence,
                        "duplicate_warning": False,
                        "duplicate_skipped": False,
                        "transactions": [],
                        "reconciliations": reconcile_views,
                    }

                # 自动直落对齐
                saved_tx_views: list[dict[str, Any]] = []
                created_cards: list[dict[str, Any]] = []
                for p in diff_entries:
                    tool_args = {
                        "ledger_id": target_ledger_id,
                        "account_id": p["account_id"],
                        "actual_balance": p["actual_balance"],
                        "scope": p["scope"],
                        "date": p["date"],
                        "memo": p["memo"],
                    }
                    if p["category_id"]:
                        tool_args["category_id"] = p["category_id"]
                    tool_res, cards, _ = agent_tools.dispatch_tool(
                        path,
                        user_id,
                        "auto_all",
                        "reconcile_account_balance",
                        tool_args,
                    )
                    if isinstance(tool_res, dict) and tool_res.get("error"):
                        raise DomainError(str(tool_res["error"]))
                    if cards:
                        created_cards.extend(cards)
                    tx_obj = tool_res.get("transaction")
                    if isinstance(tx_obj, dict):
                        saved_tx_views.append(
                            _format_tx_view(target_book, tx_obj, acc_map, cat_map, tx_id=tx_obj["id"])
                        )

                if len(diff_entries) == 1 and not balanced_entries:
                    only = diff_entries[0]
                    adj_label = "补收入" if only["diff_cents"] > 0 else "补支出"
                    summary = (
                        f"已对齐余额 · {only['account_name']} {sym}{only['actual_balance']}"
                        f"（{adj_label} {sym}{display(abs(only['diff_cents']))}）"
                    )
                    detail = (
                        f"{target_book['name']} · 账面 {only['book_balance']} → 实际 {only['actual_balance']} "
                        f"· 差额 {_signed_diff(only['diff_cents'])}"
                    )
                else:
                    summary = f"已对齐 {len(diff_entries)} 个账户余额"
                    parts = [
                        f"{p['account_name']} {p['book_balance']}→{p['actual_balance']}({_signed_diff(p['diff_cents'])})"
                        for p in diff_entries
                    ]
                    if balanced_entries:
                        parts.append(f"{len(balanced_entries)} 个已一致")
                    detail = "；".join(parts)

                if created_cards:
                    _post_pending_cards_to_agent_session(
                        path,
                        user_id=user_id,
                        cards=created_cards,
                        content=f"收到来自 **iPhone 快捷指令**的余额对齐（{detail}），已自动补差入账：",
                    )

                payload = {
                    "ok": True,
                    "status": "reconciled",
                    "intent": "reconcile",
                    "summary": summary,
                    "detail": detail,
                    "confidence": confidence,
                    "duplicate_warning": False,
                    "duplicate_skipped": False,
                    "transactions": saved_tx_views,
                    "reconciliations": reconcile_views,
                }
                single_tx_id = saved_tx_views[0]["transaction_id"] if len(saved_tx_views) == 1 else None
                _record_shortcut_run(
                    path,
                    token_id=token_id,
                    user_id=user_id,
                    image_sha256=image_sha,
                    status="reconciled",
                    response_payload=payload,
                    transaction_id=single_tx_id,
                    ledger_id=target_ledger_id,
                )
                return payload

            return await run_in_threadpool(_inspect_and_reconcile)

        if not is_bill or not isinstance(raw_items, list) or not raw_items:
            not_bill_payload = {
                "ok": False,
                "status": "not_a_bill",
                "summary": "未识别到可记账内容",
                "detail": reason or "请确认截图包含清晰的支付金额与账单信息",
                "duplicate_skipped": False,
                "transactions": [],
            }
            if not dry_run:
                await run_in_threadpool(
                    _record_shortcut_run,
                    path,
                    token_id=token_id,
                    user_id=user_id,
                    image_sha256=image_sha,
                    status="not_a_bill",
                    response_payload=not_bill_payload,
                )
            return not_bill_payload

        if len(raw_items) > 20:
            raw_items = raw_items[:20]

        # 4. 校验并归一化识别条目
        normalized_items: list[dict[str, Any]] = []
        confirm_reasons: list[str] = []
        if len(raw_items) > 1:
            confirm_reasons.append(f"单图包含 {len(raw_items)} 笔记录")
        if confidence != "high":
            confirm_reasons.append(reason or "识别置信度非高")

        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            kind = str(raw.get("kind") or "expense").strip().lower()
            if kind == "refund":
                confirm_reasons.append("退款需关联原流水")
                return {
                    "ok": False,
                    "status": "need_manual",
                    "summary": "检测到退款截图，请在网页端处理",
                    "detail": "退款需关联原消费流水，请打开「账与本」AI 助手发图自动匹配原记录",
                    "duplicate_skipped": False,
                    "transactions": [],
                }
            if kind not in ("expense", "income", "transfer", "repayment"):
                kind = "expense"
                confidence = "low"

            src_id, src_ok = _resolve_account_id(raw.get("source_account_id"), ledger_accounts)
            dst_id, dst_ok = _resolve_account_id(raw.get("destination_account_id"), ledger_accounts)
            cat_id, cat_ok = _resolve_category_id(raw.get("category_id"), kind, ledger_categories)

            if not src_ok or not dst_ok:
                confidence = "medium"
                if "账户需核对" not in confirm_reasons:
                    confirm_reasons.append("账户需核对")

            if kind in ("expense", "income") and not cat_ok:
                pool = [cat for cat in ledger_categories if cat.get("kind") == kind]
                if pool:
                    cat_id = pool[0]["id"]
                    confidence = "medium"
                    if "分类需核对" not in confirm_reasons:
                        confirm_reasons.append("分类需核对")
                else:
                    return {
                        "ok": False,
                        "status": "need_manual",
                        "summary": f"账本「{target_book['name']}」缺少{KIND_LABELS[kind]}分类",
                        "detail": "请先在网页端创建对应分类后再试",
                        "duplicate_skipped": False,
                        "transactions": [],
                    }

            if kind == "expense":
                dst_id = None
            elif kind == "income":
                src_id = None
            else:
                cat_id = None
                if not src_id or not dst_id or src_id == dst_id:
                    return {
                        "ok": False,
                        "status": "need_manual",
                        "summary": f"{KIND_LABELS[kind]}账户识别不完整",
                        "detail": reason or "未能从截图中识别出转出和转入两个不同账户，请在网页端 AI 助手中补充记账",
                        "duplicate_skipped": False,
                        "transactions": [],
                    }

            tx_date = str(raw.get("date") or today_str).strip()
            raw_time = str(raw.get("occurred_time") or "").strip()
            if raw_time:
                m_time = re.search(r"\b([01]?[0-9]|2[0-3]):([0-5][0-9])", raw_time)
                raw_time = f"{int(m_time.group(1)):02d}:{m_time.group(2)}" if m_time else ""
            elif tx_date == today_str:
                raw_time = now_cn.strftime("%H:%M")

            tx_raw = {
                "external_key": f"shortcut-{uuid4().hex[:16]}",
                "kind": kind,
                "date": tx_date,
                "occurred_time": raw_time or None,
                "amount": raw.get("amount"),
                "source_account_id": src_id,
                "destination_account_id": dst_id,
                "category_id": cat_id,
                "memo": str(raw.get("memo") or "").strip(),
            }
            try:
                model = agent_tools._build_tx_model(tx_raw)
            except DomainError as exc:
                return {
                    "ok": False,
                    "status": "invalid_bill",
                    "summary": "识图字段校验未通过",
                    "detail": exc.message,
                    "duplicate_skipped": False,
                    "transactions": [],
                }
            normalized_items.append(model.model_dump())

        if not normalized_items:
            return {
                "ok": False,
                "status": "not_a_bill",
                "summary": "未识别到可记账内容",
                "detail": reason or "请重新截取包含明确金额的支付页面",
                "duplicate_skipped": False,
                "transactions": [],
            }

        # 5. 检查是否与同币种账本已有流水疑似重复，并组装展示数据
        def _inspect_and_commit():
            with db.reading(path) as c:
                acc_map = agent_tools._account_names_map(c, target_ledger_id)
                cat_map = agent_tools._category_names_map(c, target_ledger_id)
                dup_ledger_name = None
                for it in normalized_items:
                    found_name = _find_existing_duplicate_ledger(c, user_id, target_book, it)
                    if found_name:
                        dup_ledger_name = found_name
                        break
                dup_warning = dup_ledger_name is not None

            if dup_warning:
                dup_msg = (
                    f"疑似与「{dup_ledger_name}」账本已有流水重复"
                    if dup_ledger_name != target_book["name"]
                    else "疑似与已有流水重复"
                )
                if dup_msg not in confirm_reasons:
                    confirm_reasons.append(dup_msg)

            preview_views = [_format_tx_view(target_book, it, acc_map, cat_map) for it in normalized_items]
            if dry_run:
                agent_tools._dry_validate_action(
                    path,
                    user_id,
                    "record_transactions",
                    {"ledger_id": target_ledger_id, "items": normalized_items},
                )
                first = preview_views[0]
                s_title, s_detail = _format_single_summary(target_book, first)
                return {
                    "ok": True,
                    "status": "dry_run",
                    "summary": s_title.replace("已记账", "测试识别（未入账）", 1)
                    if len(preview_views) == 1
                    else f"测试识别成功（{len(preview_views)} 笔 · 未入账）",
                    "detail": s_detail if len(preview_views) == 1 else "、".join(f"{v['kind_label']} {v['amount']}" for v in preview_views),
                    "confidence": confidence,
                    "duplicate_warning": dup_warning,
                    "duplicate_skipped": False,
                    "transactions": preview_views,
                }, None

            needs_confirm = len(normalized_items) > 1 or confidence != "high" or dup_warning
            if needs_confirm:
                tool_res, cards, _ = agent_tools.dispatch_tool(
                    path,
                    user_id,
                    "confirm_all",
                    "record_transactions",
                    {"ledger_id": target_ledger_id, "items": normalized_items},
                )
                if isinstance(tool_res, dict) and tool_res.get("error"):
                    raise DomainError(str(tool_res["error"]))
                card = cards[0]
                _post_pending_card_to_agent_session(
                    path,
                    user_id=user_id,
                    card=card,
                    reasons=confirm_reasons,
                    count=len(normalized_items),
                )
                total_cents = sum(money(it["amount"]) for it in normalized_items)
                sym = _currency_prefix(target_book["currency"])
                reason_str = "、".join(confirm_reasons) or "需人工确认"
                payload = {
                    "ok": True,
                    "status": "need_confirm",
                    "action_id": card["action_id"],
                    "summary": f"已生成待确认卡片（{len(normalized_items)} 笔 · {sym}{display(total_cents)}）",
                    "detail": f"请打开「账与本」AI 助手核对确认（{reason_str}）",
                    "confidence": confidence,
                    "duplicate_warning": dup_warning,
                    "duplicate_skipped": False,
                    "transactions": preview_views,
                }
                _record_shortcut_run(
                    path,
                    token_id=token_id,
                    user_id=user_id,
                    image_sha256=image_sha,
                    status="need_confirm",
                    response_payload=payload,
                    ledger_id=target_ledger_id,
                )
                return payload, None

            # 单笔高置信度无重复：直接落库、写审计日志，并在网页 AI 助手会话展示已入账卡片
            tool_res, cards, _ = agent_tools.dispatch_tool(
                path,
                user_id,
                "auto_all",
                "record_transactions",
                {"ledger_id": target_ledger_id, "items": normalized_items},
            )
            if isinstance(tool_res, dict) and tool_res.get("error"):
                raise DomainError(str(tool_res["error"]))
            saved_tx = (tool_res.get("transactions") or [])[0]
            tx_view = _format_tx_view(target_book, saved_tx, acc_map, cat_map, tx_id=saved_tx["id"])
            summary, detail = _format_single_summary(target_book, tx_view)
            if cards:
                _post_pending_cards_to_agent_session(
                    path,
                    user_id=user_id,
                    cards=cards,
                    content=f"收到来自 **iPhone 快捷指令**的截图记账，已自动入账（{detail}）：",
                )
            payload = {
                "ok": True,
                "status": "recorded",
                "summary": summary,
                "detail": detail,
                "confidence": confidence,
                "duplicate_warning": False,
                "duplicate_skipped": False,
                "transactions": [tx_view],
            }
            _record_shortcut_run(
                path,
                token_id=token_id,
                user_id=user_id,
                image_sha256=image_sha,
                status="recorded",
                response_payload=payload,
                transaction_id=saved_tx["id"],
                ledger_id=target_ledger_id,
            )
            return payload, saved_tx["id"]

        result_payload, _ = await run_in_threadpool(_inspect_and_commit)
        return result_payload

    @api.post("/undo")
    async def undo_recent(request: Request, data: ShortcutUndoIn):
        grant = request.state.shortcut
        def _do_undo():
            now_ts = security.timestamp()
            with db.transaction(path) as c:
                run = c.execute(
                    """SELECT id, ledger_id, transaction_id, created_at
                       FROM shortcut_runs
                       WHERE token_id=? AND user_id=? AND transaction_id=? AND status IN ('recorded', 'reconciled')
                       ORDER BY created_at DESC LIMIT 1""",
                    (grant["token_id"], grant["user_id"], data.transaction_id),
                ).fetchone()
                if run is None or not run["ledger_id"]:
                    raise DomainError("未找到当前令牌近期创建的该笔流水", 404)
                if now_ts - int(run["created_at"]) > UNDO_WINDOW_SECONDS:
                    raise DomainError("已超过 10 分钟快捷撤销时限，请前往网页端流水页操作", 409)
                voided = service.void_transaction(c, run["ledger_id"], run["transaction_id"], data.reason)
                c.execute("UPDATE shortcut_runs SET status='voided' WHERE id=?", (run["id"],))
                return {
                    "ok": True,
                    "status": "voided",
                    "transaction_id": voided["id"],
                    "summary": f"已撤销该笔流水（{voided['amount']}）",
                    "detail": f"{voided['date']} · {voided.get('memo') or '快捷指令撤销'}",
                }

        return await run_in_threadpool(_do_undo)

    return api
