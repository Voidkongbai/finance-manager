"""Agent 单会话运行时：流式 Tool Calling 编排与 >200k 上下文自动压缩。"""
from __future__ import annotations

import asyncio
import base64
import binascii
from collections.abc import AsyncIterator
import json
import logging
import re
from typing import Any

from starlette.concurrency import run_in_threadpool

from . import agent_crypto, agent_llm, agent_prompts, agent_tools, db
from .models import DomainError

logger = logging.getLogger("finance_manager.agent")

CONTEXT_LIMIT_TOKENS = 200_000
KEEP_RECENT_TURNS = 6
MAX_TOOL_ITERATIONS = 8
MAX_IMAGES_PER_MESSAGE = 4
MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_TOTAL_IMAGE_BYTES = 10 * 1024 * 1024
MAX_CONTEXT_IMAGES = 6
IMAGE_TOKEN_ESTIMATE = 1200
ALLOWED_IMAGE_TYPES = frozenset({"image/jpeg", "image/png", "image/webp", "image/gif"})

TOOL_LABELS = {
    "load_skill": "加载专业技能规程",
    "manage_memory": "读写长期记账记忆",
    "get_workspace_context": "读取账本、账户与分类字典",
    "search_transactions": "检索历史流水",
    "analyze_finances": "计算收支统计与环比分析",
    "inspect_recurring_and_assets": "查询周期账单与实物资产",
    "record_transactions": "记录财务流水",
    "reconcile_account_balance": "核对账户余额并计算补差",
    "modify_or_void_transaction": "变更或作废历史流水",
    "manage_taxonomy": "管理账本、账户或分类",
    "manage_recurring_bill": "管理周期账单",
    "manage_physical_asset": "管理实物资产",
    "web_search": "联网搜索商品与公开信息",
    "web_fetch": "读取网页正文详情",
}

_USER_LOCKS: dict[str, asyncio.Lock] = {}
# 仅在进程内存中暂存单轮未结束 agent-loop 的思考内容（绝不落库），供本轮工具调用循环与中断后重试续传
_PENDING_TURN_REASONING: dict[str, dict[int, dict[str, Any]]] = {}


def _user_lock(user_id: str) -> asyncio.Lock:
    lock = _USER_LOCKS.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        _USER_LOCKS[user_id] = lock
    return lock


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    non_ascii = sum(1 for ch in text if ord(ch) > 127)
    ascii_chars = len(text) - non_ascii
    return max(1, int(non_ascii * 1.4 + ascii_chars / 3.6))


def _ensure_session_row(c, user_id: str) -> dict[str, Any]:
    row = c.execute("SELECT * FROM agent_sessions WHERE user_id=?", (user_id,)).fetchone()
    if row is None:
        ts = db.now()
        c.execute(
            "INSERT INTO agent_sessions(user_id,summary,summary_tokens,last_prompt_tokens,compaction_count,updated_at) "
            "VALUES(?, '', 0, 0, 0, ?)",
            (user_id, ts),
        )
        row = c.execute("SELECT * FROM agent_sessions WHERE user_id=?", (user_id,)).fetchone()
    return dict(row)


def _detect_image_mime(raw: bytes) -> str | None:
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


def _validate_and_normalize_images(raw_images: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    if not raw_images:
        return []
    if len(raw_images) > MAX_IMAGES_PER_MESSAGE:
        raise DomainError(f"单条消息最多上传 {MAX_IMAGES_PER_MESSAGE} 张图片")
    normalized: list[dict[str, str]] = []
    total_bytes = 0
    for idx, item in enumerate(raw_images, start=1):
        media_type = str(item.get("media_type") or "").strip().lower()
        if media_type not in ALLOWED_IMAGE_TYPES:
            raise DomainError(f"第 {idx} 张图片格式不支持，仅支持 JPG、PNG、WebP、GIF")
        raw_b64 = str(item.get("data") or "").strip()
        if raw_b64.startswith("data:"):
            parts = raw_b64.split(",", 1)
            raw_b64 = parts[1].strip() if len(parts) == 2 else ""
        cleaned_b64 = re.sub(r"\s+", "", raw_b64)
        if not cleaned_b64:
            raise DomainError(f"第 {idx} 张图片数据为空")
        try:
            decoded = base64.b64decode(cleaned_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise DomainError(f"第 {idx} 张图片编码无效") from exc
        if not decoded:
            raise DomainError(f"第 {idx} 张图片内容为空")
        if len(decoded) > MAX_IMAGE_BYTES:
            raise DomainError(f"第 {idx} 张图片超过 4MB 限制，请压缩后再试")
        total_bytes += len(decoded)
        if total_bytes > MAX_TOTAL_IMAGE_BYTES:
            raise DomainError("单次上传图片总大小超过 10MB 限制")
        detected = _detect_image_mime(decoded)
        if detected is None:
            raise DomainError(f"第 {idx} 张文件不是有效的 JPG/PNG/WebP/GIF 图片")
        raw_name = str(item.get("name") or "").strip()
        safe_name = re.sub(r"[\x00-\x1f\x7f]", "", raw_name)[:120]
        normalized.append({
            "media_type": detected,
            "data": cleaned_b64,
            "name": safe_name,
        })
    return normalized


def _parse_user_meta(cards_json: str | None) -> tuple[str, list[dict[str, str]]]:
    if not cards_json:
        return "", []
    try:
        meta = json.loads(cards_json)
    except Exception:
        return "", []
    if not isinstance(meta, dict):
        return "", []
    runtime_ctx = str(meta.get("runtime_context") or "")
    raw_imgs = meta.get("images")
    images: list[dict[str, str]] = []
    if isinstance(raw_imgs, list):
        for img in raw_imgs:
            if isinstance(img, dict) and img.get("media_type") and img.get("data"):
                images.append({
                    "media_type": str(img["media_type"]),
                    "data": str(img["data"]),
                    "name": str(img.get("name") or ""),
                })
    return runtime_ctx, images


def _load_active_llm_messages(c, user_id: str) -> list[dict[str, Any]]:
    rows = c.execute(
        "SELECT id,role,content,tool_calls_json,tool_call_id,tool_name,cards_json,token_estimate,created_at "
        "FROM agent_messages WHERE user_id=? AND compacted=0 AND role IN ('user','assistant','tool') ORDER BY id",
        (user_id,),
    ).fetchall()
    msgs: list[dict[str, Any]] = []
    for r in rows:
        content = r["content"]
        images: list[dict[str, str]] = []
        if r["role"] == "user" and r["cards_json"]:
            runtime_ctx, images = _parse_user_meta(r["cards_json"])
            if not content and images:
                content = f"（用户上传了 {len(images)} 张图片，请结合图片内容处理）"
            if runtime_ctx:
                content = f"{content}\n\n{runtime_ctx}" if content else runtime_ctx
        item: dict[str, Any] = {
            "id": r["id"],
            "role": r["role"],
            "content": content,
            "token_estimate": r["token_estimate"],
            "created_at": r["created_at"],
        }
        if images:
            item["images"] = images
        if r["tool_calls_json"]:
            try:
                item["tool_calls"] = json.loads(r["tool_calls_json"])
            except Exception:
                pass
        if r["tool_call_id"]:
            item["tool_call_id"] = r["tool_call_id"]
        if r["tool_name"]:
            item["tool_name"] = r["tool_name"]
        msgs.append(item)

    # 限制上下文中同时携带的历史原图总数，避免多轮附图导致请求体过大
    kept_images = 0
    for item in reversed(msgs):
        imgs = item.get("images")
        if not imgs:
            continue
        if kept_images == 0 or kept_images + len(imgs) <= MAX_CONTEXT_IMAGES:
            kept_images += len(imgs)
        else:
            count = len(imgs)
            item.pop("images", None)
            note = f"[此前附带 {count} 张历史图片，已省略原图，请参考上文识别结果]"
            item["content"] = f"{note}\n{item['content']}" if item["content"] else note
    return msgs


def _estimate_context_tokens(system_prompt: str, session: dict[str, Any], active_msgs: list[dict[str, Any]]) -> int:
    msg_tokens = sum(
        (m.get("token_estimate") or estimate_tokens(m.get("content") or "")) + 8 for m in active_msgs
    )
    sys_tokens = estimate_tokens(system_prompt) + 900  # 包含工具 schema 估算开销
    estimated = sys_tokens + msg_tokens
    reported = int(session.get("last_prompt_tokens") or 0)
    return max(estimated, reported) if active_msgs else sys_tokens


def _user_context_limit(c, user_id: str) -> int:
    row = c.execute("SELECT context_limit FROM agent_configs WHERE user_id=?", (user_id,)).fetchone()
    if row and row["context_limit"]:
        return int(row["context_limit"])
    return CONTEXT_LIMIT_TOKENS


def load_decrypted_config(db_path: str, user_id: str) -> dict[str, Any]:
    env_cfg = agent_crypto.load_server_llm_defaults()
    if env_cfg["error"]:
        raise DomainError(f".env 中的 LLM_BASE_URL 配置无效：{env_cfg['error']}", 400)
    if not env_cfg["available"]:
        raise DomainError("请先在本地 .env 文件中配置 LLM_BASE_URL、LLM_API_KEY 与 LLM_MODEL", 400)

    with db.reading(db_path) as c:
        row = c.execute(
            "SELECT model,write_mode,context_limit,reasoning_effort FROM agent_configs WHERE user_id=?",
            (user_id,),
        ).fetchone()

    model_name = ((row["model"] if row else "") or str(env_cfg["model"])).strip()
    if not model_name:
        raise DomainError("请在本地 .env（LLM_MODEL）或设置中指定模型名称", 400)

    default_effort = str(env_cfg.get("reasoning_effort") or "")
    custom_effort = agent_crypto.normalize_reasoning_effort(
        str(row["reasoning_effort"] or "") if row else ""
    )
    effective_effort = custom_effort or default_effort

    return {
        "base_url": str(env_cfg["base_url"]),
        "api_format": str(env_cfg["api_format"]),
        "model": model_name,
        "reasoning_effort": effective_effort,
        "api_key": str(env_cfg["api_key"]),
        "use_proxy": bool(env_cfg["use_proxy"]),
        "write_mode": str(row["write_mode"]) if (row and row["write_mode"]) else "smart",
        "context_limit": int(row["context_limit"] or CONTEXT_LIMIT_TOKENS) if row else CONTEXT_LIMIT_TOKENS,
    }


def _build_runtime_prompt(c, user_id: str, username: str, summary: str) -> str:
    memories = [
        dict(r)
        for r in c.execute(
            "SELECT id,category,content FROM agent_memories WHERE user_id=? ORDER BY updated_at DESC",
            (user_id,),
        )
    ]
    skills = agent_prompts.all_skills(c, user_id, enabled_only=True)
    return agent_prompts.build_system_prompt(
        username=username,
        memories=memories,
        skills=skills,
        session_summary=summary,
    )


def _lookup_active_ledger(c, user_id: str, active_ledger_id: str | None) -> dict[str, Any] | None:
    if not active_ledger_id:
        return None
    row = c.execute(
        "SELECT id,name,currency FROM ledgers WHERE id=? AND owner_user_id=?",
        (active_ledger_id, user_id),
    ).fetchone()
    return dict(row) if row else None


def _select_compaction_cut(
    active_msgs: list[dict[str, Any]], *, force: bool = False, limit: int = CONTEXT_LIMIT_TOKENS
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    user_indices = [idx for idx, msg in enumerate(active_msgs) if msg["role"] == "user"]
    if len(user_indices) <= 1:
        return [], active_msgs
    if len(user_indices) > KEEP_RECENT_TURNS:
        cut = user_indices[-KEEP_RECENT_TURNS]
        return active_msgs[:cut], active_msgs[cut:]
    if force or sum((m.get("token_estimate") or 0) for m in active_msgs) >= limit // 2:
        keep_turns = min(2, len(user_indices) - 1)
        cut = user_indices[-keep_turns]
        return active_msgs[:cut], active_msgs[cut:]
    return [], active_msgs


def _format_transcript_for_summary(old_summary: str, to_compact: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    if old_summary.strip():
        lines.append("### 已有历史摘要\n" + old_summary.strip())
    lines.append("### 新增待压缩对话记录")
    for msg in to_compact:
        role = msg["role"]
        content = (msg.get("content") or "").strip()
        if role == "tool":
            if len(content) > 2000:
                content = content[:2000] + "…(已截断)"
            lines.append(f"[工具 {msg.get('tool_name') or ''}]: {content}")
        elif role == "assistant":
            tc_names = [tc.get("name", "") for tc in (msg.get("tool_calls") or [])]
            prefix = f"[助手 调用:{','.join(tc_names)}] " if tc_names else "[助手]: "
            if len(content) > 2500:
                content = content[:2500] + "…"
            lines.append(prefix + (content or "(仅调用工具)"))
        else:
            img_count = len(msg.get("images") or [])
            img_tag = f"[附带 {img_count} 张图片] " if img_count else ""
            if len(content) > 2500:
                content = content[:2500] + "…"
            lines.append(f"[用户]: {img_tag}{content}")
    joined = "\n".join(lines)
    if len(joined) > 60_000:
        joined = joined[:20_000] + "\n…(中间较早细节已省略)…\n" + joined[-35_000:]
    return joined


def _fallback_summary(old_summary: str, to_compact: list[dict[str, Any]]) -> str:
    bullets = []
    if old_summary.strip():
        bullets.append(old_summary.strip()[:1200])
    for msg in to_compact[-12:]:
        if msg["role"] in ("user", "assistant") and (msg.get("content") or "").strip():
            role_zh = "用户" if msg["role"] == "user" else "助手"
            snippet = (msg["content"].strip().replace("\n", " "))[:160]
            bullets.append(f"- {role_zh}：{snippet}")
    return "\n".join(bullets)[:2400] or "历史上下文已压缩。"


async def compact_session(
    db_path: str,
    user_id: str,
    *,
    cfg: dict[str, Any] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    with db.transaction(db_path) as c:
        session = _ensure_session_row(c, user_id)
        active_msgs = _load_active_llm_messages(c, user_id)
        limit = int((cfg or {}).get("context_limit") or _user_context_limit(c, user_id))

    to_compact, kept = _select_compaction_cut(active_msgs, force=force, limit=limit)
    if not to_compact:
        return {
            "compacted": False,
            "reason": "当前对话轮次较少，暂无需压缩",
            "compaction_count": session["compaction_count"],
            "summary": session["summary"],
        }

    transcript = _format_transcript_for_summary(session["summary"], to_compact)
    new_summary = ""
    if cfg is None:
        try:
            cfg = load_decrypted_config(db_path, user_id)
        except DomainError:
            cfg = None

    if cfg is not None:
        try:
            res = await agent_llm.complete_text(
                base_url=cfg["base_url"],
                api_key=cfg["api_key"],
                model=cfg["model"],
                system_prompt=agent_prompts.COMPACTION_SYSTEM_PROMPT,
                messages=[{"role": "user", "content": transcript}],
                api_format=cfg["api_format"],
                use_proxy=cfg["use_proxy"],
                temperature=0.1,
                max_tokens=1800,
            )
            new_summary = (res.get("text") or "").strip()
        except Exception:
            new_summary = ""

    if not new_summary:
        new_summary = _fallback_summary(session["summary"], to_compact)

    summary_tokens = estimate_tokens(new_summary)
    kept_tokens = sum((m.get("token_estimate") or estimate_tokens(m.get("content") or "")) + 8 for m in kept)
    new_estimate = summary_tokens + kept_tokens + 1200
    compact_ids = [m["id"] for m in to_compact]

    with db.transaction(db_path) as c:
        slots = ",".join("?" for _ in compact_ids)
        c.execute(f"UPDATE agent_messages SET compacted=1 WHERE user_id=? AND id IN ({slots})", [user_id, *compact_ids])
        new_count = int(session["compaction_count"]) + 1
        ts = db.now()
        c.execute(
            "UPDATE agent_sessions SET summary=?, summary_tokens=?, last_prompt_tokens=?, compaction_count=?, updated_at=? WHERE user_id=?",
            (new_summary, summary_tokens, new_estimate, new_count, ts, user_id),
        )
        notice_text = f"上下文已自动压缩（第 {new_count} 次 · 浓缩了 {len(compact_ids)} 条历史记录，保留近期对话与长期记忆）"
        c.execute(
            "INSERT INTO agent_messages(user_id,role,content,token_estimate,compacted,created_at) VALUES(?,?,?,?,0,?)",
            (user_id, "system_notice", notice_text, 0, ts),
        )

    return {
        "compacted": True,
        "compacted_messages": len(compact_ids),
        "compaction_count": new_count,
        "summary": new_summary,
        "context_tokens": new_estimate,
        "context_limit": limit,
    }


def _hydrate_cards_batch(c, user_id: str, card_lists: list[list[dict[str, Any]]]) -> list[list[dict[str, Any]]]:
    """一次性批量水合多条消息中的待确认卡片与流水卡片状态，避免 N+1 查询。"""
    action_ids: list[str] = []
    tx_ids: list[str] = []
    for cards in card_lists:
        for card in cards:
            if card.get("type") == "pending_action" and card.get("action_id"):
                action_ids.append(str(card["action_id"]))
            elif card.get("type") == "transaction_recorded" and card.get("transaction_id"):
                tx_ids.append(str(card["transaction_id"]))

    pending_rows: dict[str, dict[str, Any]] = {}
    if action_ids:
        unique_actions = list(dict.fromkeys(action_ids))
        slots = ",".join("?" for _ in unique_actions)
        pending_rows = {
            r["id"]: dict(r)
            for r in c.execute(
                f"SELECT id,status,result_json,resolved_at FROM agent_pending_actions "
                f"WHERE user_id=? AND id IN ({slots})",
                [user_id, *unique_actions],
            )
        }

    tx_status: dict[str, str] = {}
    if tx_ids:
        unique_txs = list(dict.fromkeys(tx_ids))
        slots = ",".join("?" for _ in unique_txs)
        rows = c.execute(
            f"SELECT t.id, t.status FROM transactions t "
            f"JOIN ledgers l ON l.id = t.ledger_id "
            f"WHERE l.owner_user_id=? AND t.id IN ({slots})",
            [user_id, *unique_txs],
        ).fetchall()
        tx_status = {r["id"]: r["status"] for r in rows}

    hydrated_lists: list[list[dict[str, Any]]] = []
    for cards in card_lists:
        out: list[dict[str, Any]] = []
        for card in cards:
            copy = dict(card)
            if copy.get("type") == "pending_action" and copy.get("action_id") in pending_rows:
                st = pending_rows[copy["action_id"]]
                copy["status"] = st["status"]
                copy["resolved_at"] = st["resolved_at"]
            elif copy.get("type") == "transaction_recorded" and copy.get("transaction_id") in tx_status:
                copy["status"] = tx_status[copy["transaction_id"]]
            out.append(copy)
        hydrated_lists.append(out)
    return hydrated_lists


def _hydrate_cards_in_db(c, user_id: str, cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not cards:
        return []
    return _hydrate_cards_batch(c, user_id, [cards])[0]


def get_message_image(db_path: str, user_id: str, message_id: int, image_index: int) -> tuple[bytes, str]:
    """按用户权限读取单条历史消息附带的原始图片二进制（供独立缓存端点返回）。"""
    if message_id <= 0 or image_index < 0:
        raise DomainError("图片不存在", 404)
    with db.reading(db_path) as c:
        row = c.execute(
            "SELECT cards_json FROM agent_messages WHERE id=? AND user_id=? AND role='user'",
            (message_id, user_id),
        ).fetchone()
    if row is None or not row["cards_json"]:
        raise DomainError("图片不存在", 404)
    _, images = _parse_user_meta(row["cards_json"])
    if image_index >= len(images):
        raise DomainError("图片不存在", 404)
    img = images[image_index]
    try:
        raw = base64.b64decode(img["data"], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise DomainError("图片数据已损坏", 404) from exc
    media_type = img.get("media_type") or _detect_image_mime(raw) or "application/octet-stream"
    return raw, media_type


def _collect_trailing_tool_turn(c, user_id: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]] | None:
    """检查未压缩消息末尾是否停在未收尾的工具调用链（user -> assistant(tool_calls) -> tool...）。"""
    rows = c.execute(
        "SELECT id,role,content,tool_calls_json,tool_name,cards_json,created_at "
        "FROM agent_messages WHERE user_id=? AND compacted=0 ORDER BY id DESC LIMIT 40",
        (user_id,),
    ).fetchall()
    if not rows or rows[0]["role"] != "tool":
        return None
    tail: list[dict[str, Any]] = []
    user_row: dict[str, Any] | None = None
    for row in rows:
        item = dict(row)
        role = item["role"]
        if role == "tool":
            tail.append(item)
            continue
        if role == "assistant" and item.get("tool_calls_json"):
            tail.append(item)
            continue
        if role == "user":
            user_row = item
            break
        return None
    if not user_row:
        return None
    tail.reverse()
    tool_steps: list[dict[str, Any]] = []
    cards: list[dict[str, Any]] = []
    last_tool: dict[str, Any] | None = None
    for item in tail:
        if item["role"] != "tool":
            continue
        last_tool = item
        t_ok = True
        try:
            parsed = json.loads(item["content"] or "{}")
            if isinstance(parsed, dict) and parsed.get("error"):
                t_ok = False
        except Exception:
            pass
        tool_steps.append({
            "name": item["tool_name"] or "tool",
            "label": TOOL_LABELS.get(item["tool_name"] or "", item["tool_name"] or "工具调用"),
            "ok": t_ok,
        })
        if item.get("cards_json"):
            try:
                cards.extend(json.loads(item["cards_json"]))
            except Exception:
                pass
    if not last_tool:
        return None
    return user_row, tool_steps, _hydrate_cards_in_db(c, user_id, cards), last_tool


def _build_timeline_entries(raw_rows: list[Any], *, is_latest_page: bool) -> list[tuple[int, dict[str, Any]]]:
    """将原始 agent_messages 行归并为前端可见对话气泡，同时记录每个气泡起始 DB id。"""
    entries: list[tuple[int, dict[str, Any]]] = []
    pending_tools: list[dict[str, Any]] = []
    pending_cards: list[dict[str, Any]] = []
    pending_partial_texts: list[str] = []
    pending_first_id: int | None = None
    last_tool_meta: tuple[int, str] | None = None

    for r in raw_rows:
        role = r["role"]
        row_id = int(r["id"])
        if role == "tool":
            if pending_first_id is None:
                pending_first_id = row_id
            t_ok = True
            try:
                parsed = json.loads(r["content"] or "{}")
                if isinstance(parsed, dict) and parsed.get("error"):
                    t_ok = False
            except Exception:
                pass
            pending_tools.append({
                "name": r["tool_name"] or "tool",
                "label": TOOL_LABELS.get(r["tool_name"] or "", r["tool_name"] or "工具调用"),
                "ok": t_ok,
            })
            if r["cards_json"]:
                try:
                    pending_cards.extend(json.loads(r["cards_json"]))
                except Exception:
                    pass
            last_tool_meta = (row_id, r["created_at"])
            continue
        if role == "assistant" and r["tool_calls_json"]:
            if pending_first_id is None:
                pending_first_id = row_id
            if (r["content"] or "").strip():
                pending_partial_texts.append((r["content"] or "").strip())
            continue
        if role == "assistant":
            own_cards = []
            if r["cards_json"]:
                try:
                    own_cards = json.loads(r["cards_json"])
                except Exception:
                    pass
            start_id = pending_first_id if pending_first_id is not None else row_id
            entries.append((
                start_id,
                {
                    "id": row_id,
                    "role": "assistant",
                    "content": r["content"],
                    "tool_steps": pending_tools,
                    "cards": own_cards or pending_cards,
                    "compacted": bool(r["compacted"]),
                    "created_at": r["created_at"],
                },
            ))
            pending_tools = []
            pending_cards = []
            pending_partial_texts = []
            pending_first_id = None
            last_tool_meta = None
            continue
        if role in ("user", "system_notice"):
            if pending_tools or pending_cards:
                inc_start = pending_first_id if pending_first_id is not None else (last_tool_meta[0] if last_tool_meta else row_id)
                entries.append((
                    inc_start,
                    {
                        "id": f"incomplete-{last_tool_meta[0] if last_tool_meta else row_id}",
                        "role": "assistant",
                        "content": "\n\n".join(pending_partial_texts),
                        "tool_steps": pending_tools,
                        "cards": pending_cards,
                        "compacted": False,
                        "created_at": last_tool_meta[1] if last_tool_meta else r["created_at"],
                    },
                ))
            pending_tools = []
            pending_cards = []
            pending_partial_texts = []
            pending_first_id = None
            last_tool_meta = None
            _, user_images = _parse_user_meta(r["cards_json"]) if role == "user" else ("", [])
            image_refs = [
                {
                    "media_type": img["media_type"],
                    "name": img.get("name") or "",
                    "url": f"/api/agent/messages/{row_id}/images/{idx}",
                }
                for idx, img in enumerate(user_images)
            ]
            entries.append((
                row_id,
                {
                    "id": row_id,
                    "role": role,
                    "content": r["content"],
                    "images": image_refs,
                    "tool_steps": [],
                    "cards": [],
                    "compacted": bool(r["compacted"]),
                    "created_at": r["created_at"],
                },
            ))

    if pending_tools or pending_cards:
        inc_start = pending_first_id if pending_first_id is not None else (last_tool_meta[0] if last_tool_meta else 0)
        tail_msg: dict[str, Any] = {
            "id": f"incomplete-{last_tool_meta[0] if last_tool_meta else 0}",
            "role": "assistant",
            "content": "\n\n".join(pending_partial_texts),
            "tool_steps": pending_tools,
            "cards": pending_cards,
            "compacted": False,
            "created_at": last_tool_meta[1] if last_tool_meta else db.now(),
        }
        if is_latest_page:
            tail_msg["error"] = "已执行财务工具并保留结果卡片，但生成最终回复时中断，可点击重新发送继续完成回复。"
        entries.append((inc_start, tail_msg))

    return entries


def get_session_view(
    db_path: str,
    user_id: str,
    username: str,
    active_ledger_id: str | None = None,
    *,
    limit: int = 30,
    before_id: int | None = None,
) -> dict[str, Any]:
    page_limit = max(1, min(int(limit or 30), 100))
    is_latest_page = before_id is None
    with db.transaction(db_path) as c:
        session = _ensure_session_row(c, user_id)
        context_limit = _user_context_limit(c, user_id)
        if is_latest_page:
            active_llm = _load_active_llm_messages(c, user_id)
            system_prompt = _build_runtime_prompt(c, user_id, username, session["summary"])
            context_tokens = _estimate_context_tokens(system_prompt, session, active_llm)
        else:
            context_tokens = int(session.get("last_prompt_tokens") or 0)

        # 按需分批向前读取原始行，凑足 page_limit + 1 个完整对话气泡，避免腰斩中间工具链
        raw_fetch_limit = max(page_limit * 4, 80)
        max_raw_scan = 2000
        raw_rows: list[Any] = []
        entries: list[tuple[int, dict[str, Any]]] = []
        reached_db_start = False

        while True:
            if before_id is not None:
                raw_rows = c.execute(
                    "SELECT id,role,content,tool_calls_json,tool_name,cards_json,compacted,created_at "
                    "FROM agent_messages WHERE user_id=? AND id<? ORDER BY id DESC LIMIT ?",
                    (user_id, before_id, raw_fetch_limit),
                ).fetchall()
            else:
                raw_rows = c.execute(
                    "SELECT id,role,content,tool_calls_json,tool_name,cards_json,compacted,created_at "
                    "FROM agent_messages WHERE user_id=? ORDER BY id DESC LIMIT ?",
                    (user_id, raw_fetch_limit),
                ).fetchall()
            reached_db_start = len(raw_rows) < raw_fetch_limit
            ordered_rows = list(reversed(raw_rows))
            entries = _build_timeline_entries(ordered_rows, is_latest_page=is_latest_page)
            if reached_db_start or len(entries) > page_limit or raw_fetch_limit >= max_raw_scan:
                break
            raw_fetch_limit = min(raw_fetch_limit * 2, max_raw_scan)

        has_more = False
        if len(entries) > page_limit:
            entries = entries[-page_limit:]
            has_more = True
        elif not reached_db_start and entries:
            oldest_row_id = entries[0][0]
            earlier = c.execute(
                "SELECT 1 FROM agent_messages WHERE user_id=? AND id<? LIMIT 1",
                (user_id, oldest_row_id),
            ).fetchone()
            has_more = earlier is not None

        messages = [item[1] for item in entries]
        hydrated_lists = _hydrate_cards_batch(c, user_id, [m["cards"] for m in messages])
        for msg, cards in zip(messages, hydrated_lists):
            msg["cards"] = cards

        next_before_id = entries[0][0] if (has_more and entries) else None

    return {
        "mode": "full",
        "summary": session["summary"],
        "compaction_count": session["compaction_count"],
        "context_tokens": context_tokens,
        "context_limit": context_limit,
        "updated_at": session["updated_at"],
        "messages": messages,
        "has_more": has_more,
        "next_before_id": next_before_id,
    }


def get_session_delta(
    db_path: str,
    user_id: str,
    username: str,
    since_id: int,
    *,
    known_compaction_count: int | None = None,
    active_ledger_id: str | None = None,
    limit: int = 30,
) -> dict[str, Any]:
    """轻量增量同步：无新消息时仅回传数百字节的元信息与卡片状态；结构变化时自动回退全量。"""
    need_full = False
    with db.transaction(db_path) as c:
        session = _ensure_session_row(c, user_id)
        context_limit = _user_context_limit(c, user_id)

        if known_compaction_count is not None and int(session["compaction_count"]) != known_compaction_count:
            need_full = True
        else:
            anchor = c.execute(
                "SELECT id,role,compacted FROM agent_messages WHERE id=? AND user_id=?",
                (since_id, user_id),
            ).fetchone()
            need_full = anchor is None

        if not need_full:
            new_rows = c.execute(
                "SELECT id,role,content,tool_calls_json,tool_name,cards_json,compacted,created_at "
                "FROM agent_messages WHERE user_id=? AND id>? ORDER BY id ASC LIMIT 61",
                (user_id, since_id),
            ).fetchall()
            # 新增行数过多，或最末尾停在未收尾的工具调用链，统一回退全量以保证气泡归并绝对一致
            if len(new_rows) > 60:
                need_full = True
            elif new_rows and (
                new_rows[-1]["role"] == "tool"
                or (new_rows[-1]["role"] == "assistant" and new_rows[-1]["tool_calls_json"])
            ):
                need_full = True
            elif not new_rows:
                # 若本地锚点本身是未完成工具链之前，确认最新原始行无悬空 tool
                tail_row = c.execute(
                    "SELECT role,tool_calls_json FROM agent_messages WHERE user_id=? ORDER BY id DESC LIMIT 1",
                    (user_id,),
                ).fetchone()
                if tail_row and (
                    tail_row["role"] == "tool"
                    or (tail_row["role"] == "assistant" and tail_row["tool_calls_json"])
                ):
                    need_full = True

        if not need_full:
            entries = _build_timeline_entries(list(new_rows), is_latest_page=True) if new_rows else []
            new_messages = [item[1] for item in entries]
            if new_messages:
                hydrated = _hydrate_cards_batch(c, user_id, [m["cards"] for m in new_messages])
                for msg, cards in zip(new_messages, hydrated):
                    msg["cards"] = cards
                active_llm = _load_active_llm_messages(c, user_id)
                system_prompt = _build_runtime_prompt(c, user_id, username, session["summary"])
                context_tokens = _estimate_context_tokens(system_prompt, session, active_llm)
            else:
                context_tokens = int(session.get("last_prompt_tokens") or 0)

            pending_map = {
                r["id"]: {"status": r["status"], "resolved_at": r["resolved_at"]}
                for r in c.execute(
                    "SELECT id,status,resolved_at FROM agent_pending_actions "
                    "WHERE user_id=? ORDER BY created_at DESC LIMIT 50",
                    (user_id,),
                )
            }
            # 仅检查近期聊天消息卡片里实际关联的流水 ID，避免每次回传全库作废流水列表
            recent_card_rows = c.execute(
                "SELECT cards_json FROM agent_messages "
                "WHERE user_id=? AND cards_json IS NOT NULL AND cards_json<>'' "
                "ORDER BY id DESC LIMIT 80",
                (user_id,),
            ).fetchall()
            referenced_tx_ids: list[str] = []
            for row in recent_card_rows:
                try:
                    parsed_cards = json.loads(row["cards_json"])
                except Exception:
                    continue
                if not isinstance(parsed_cards, list):
                    continue
                for card in parsed_cards:
                    if isinstance(card, dict) and card.get("type") == "transaction_recorded" and card.get("transaction_id"):
                        referenced_tx_ids.append(str(card["transaction_id"]))

            voided_tx_ids: list[str] = []
            if referenced_tx_ids:
                unique_tx_ids = list(dict.fromkeys(referenced_tx_ids))
                slots = ",".join("?" for _ in unique_tx_ids)
                voided_tx_ids = [
                    r["id"]
                    for r in c.execute(
                        f"SELECT t.id FROM transactions t "
                        f"JOIN ledgers l ON l.id = t.ledger_id "
                        f"WHERE l.owner_user_id=? AND t.status='void' AND t.id IN ({slots})",
                        [user_id, *unique_tx_ids],
                    )
                ]

    if need_full:
        return get_session_view(db_path, user_id, username, active_ledger_id, limit=limit)

    return {
        "mode": "delta",
        "compaction_count": session["compaction_count"],
        "context_tokens": context_tokens,
        "context_limit": context_limit,
        "updated_at": session["updated_at"],
        "messages": new_messages,
        "card_statuses": {
            "pending_actions": pending_map,
            "voided_tx_ids": voided_tx_ids,
        },
    }


def reset_session(db_path: str, user_id: str) -> dict[str, Any]:
    _PENDING_TURN_REASONING.pop(user_id, None)
    with db.transaction(db_path) as c:
        ts = db.now()
        limit = _user_context_limit(c, user_id)
        c.execute("DELETE FROM agent_messages WHERE user_id=?", (user_id,))
        c.execute(
            "UPDATE agent_pending_actions SET status='cancelled', resolved_at=? WHERE user_id=? AND status='pending'",
            (ts, user_id),
        )
        c.execute(
            "INSERT INTO agent_sessions(user_id,summary,summary_tokens,last_prompt_tokens,compaction_count,updated_at) "
            "VALUES(?,'',0,0,0,?) ON CONFLICT(user_id) DO UPDATE SET summary='', summary_tokens=0, "
            "last_prompt_tokens=0, compaction_count=0, updated_at=excluded.updated_at",
            (user_id, ts),
        )
    return {"ok": True, "context_tokens": 0, "context_limit": limit}


async def run_chat_stream(
    db_path: str,
    user: dict[str, Any],
    message: str,
    active_ledger_id: str | None = None,
    *,
    retry_last: bool = False,
    images: list[dict[str, Any]] | None = None,
) -> AsyncIterator[dict[str, Any]]:
    user_id = user["id"]
    username = user["username"]
    lock = _user_lock(user_id)
    if lock.locked():
        raise DomainError("上一条对话仍在回复中，请稍候片刻再发送", 409)

    async with lock:
        cfg = await run_in_threadpool(load_decrypted_config, db_path, user_id)
        cleaned = (message or "").strip()
        normalized_images = _validate_and_normalize_images(images)
        if not retry_last and not cleaned and not normalized_images:
            raise DomainError("请输入你想记账或咨询的内容，或上传图片")
        if len(cleaned) > 30_000:
            raise DomainError("单条消息不能超过 30,000 字符")

        # 写入或复用待重试用户消息（支持末尾为 user 或 tool 时无缝续跑），最大化 KV 缓存命中
        def _save_or_reuse_user_msg():
            with db.transaction(db_path) as c:
                _ensure_session_row(c, user_id)
                active_ledger = _lookup_active_ledger(c, user_id, active_ledger_id)
                runtime_ctx = agent_prompts.format_runtime_context(active_ledger, cfg["write_mode"])
                ts = db.now()
                trailing_tool_turn = _collect_trailing_tool_turn(c, user_id)
                if retry_last:
                    if trailing_tool_turn is not None:
                        user_row, resumed_steps, resumed_cards, _ = trailing_tool_turn
                        c.execute("UPDATE agent_sessions SET updated_at=? WHERE user_id=?", (ts, user_id))
                        return user_row["id"], user_row["created_at"], resumed_steps, resumed_cards
                    last_row = c.execute(
                        "SELECT id,role,content,cards_json,created_at FROM agent_messages "
                        "WHERE user_id=? AND compacted=0 ORDER BY id DESC LIMIT 1",
                        (user_id,),
                    ).fetchone()
                    if last_row and last_row["role"] == "user":
                        reused_content = last_row["content"] or cleaned
                        _, existing_images = _parse_user_meta(last_row["cards_json"])
                        kept_images = existing_images or normalized_images
                        reused_meta: dict[str, Any] = {"runtime_context": runtime_ctx}
                        if kept_images:
                            reused_meta["images"] = kept_images
                        user_tokens = (
                            estimate_tokens(reused_content)
                            + estimate_tokens(runtime_ctx)
                            + len(kept_images) * IMAGE_TOKEN_ESTIMATE
                        )
                        c.execute(
                            "UPDATE agent_messages SET cards_json=?, token_estimate=? WHERE id=? AND user_id=?",
                            (
                                json.dumps(reused_meta, ensure_ascii=False),
                                user_tokens,
                                last_row["id"],
                                user_id,
                            ),
                        )
                        c.execute("UPDATE agent_sessions SET updated_at=? WHERE user_id=?", (ts, user_id))
                        return last_row["id"], last_row["created_at"], [], []
                elif trailing_tool_turn is not None:
                    # 用户放弃重试并发送新消息时，先为上一轮残留的工具结果归档一条带卡片的助手消息，既保留卡片又保持上下文角色合法
                    _, _, prev_cards, _ = trailing_tool_turn
                    archive_text = "已完成上述财务操作。" if prev_cards else "已完成上一步工具调用。"
                    cur_arch = c.execute(
                        "INSERT INTO agent_messages(user_id,role,content,cards_json,token_estimate,compacted,created_at) "
                        "VALUES(?,?,?,?,?,0,?)",
                        (
                            user_id,
                            "assistant",
                            archive_text,
                            json.dumps(prev_cards, ensure_ascii=False) if prev_cards else None,
                            estimate_tokens(archive_text),
                            ts,
                        ),
                    )
                    arch_id = cur_arch.lastrowid
                    for card in prev_cards:
                        if card.get("type") == "pending_action" and card.get("action_id"):
                            c.execute(
                                "UPDATE agent_pending_actions SET message_id=? WHERE id=? AND user_id=?",
                                (arch_id, card["action_id"], user_id),
                            )
                if not cleaned and not normalized_images:
                    raise DomainError("没有可重新发送的用户消息")
                user_meta: dict[str, Any] = {"runtime_context": runtime_ctx}
                if normalized_images:
                    user_meta["images"] = normalized_images
                user_tokens = (
                    estimate_tokens(cleaned)
                    + estimate_tokens(runtime_ctx)
                    + len(normalized_images) * IMAGE_TOKEN_ESTIMATE
                )
                cur = c.execute(
                    "INSERT INTO agent_messages(user_id,role,content,cards_json,token_estimate,compacted,created_at) "
                    "VALUES(?,?,?,?,?,0,?)",
                    (
                        user_id,
                        "user",
                        cleaned,
                        json.dumps(user_meta, ensure_ascii=False),
                        user_tokens,
                        ts,
                    ),
                )
                c.execute("UPDATE agent_sessions SET updated_at=? WHERE user_id=?", (ts, user_id))
                return cur.lastrowid, ts, [], []

        user_msg_id, user_ts, turn_tool_steps, turn_cards = await run_in_threadpool(_save_or_reuse_user_msg)
        yield {"type": "user_saved", "id": user_msg_id, "created_at": user_ts}

        # 新一轮用户提问立即清空上一轮残留的内存思考缓存；若是同一轮工具中断后重试则沿用内存缓存
        if retry_last and turn_tool_steps:
            turn_reasoning_by_msg_id: dict[int, dict[str, Any]] = dict(_PENDING_TURN_REASONING.get(user_id) or {})
        else:
            _PENDING_TURN_REASONING.pop(user_id, None)
            turn_reasoning_by_msg_id = {}

        any_mutated = any(c.get("type") == "transaction_recorded" for c in turn_cards)
        final_text = ""
        last_context_tokens = 0

        for step in range(MAX_TOOL_ITERATIONS):
            def _prepare_prompt_and_msgs():
                with db.reading(db_path) as c:
                    session = _ensure_session_row(c, user_id)
                    active_msgs = _load_active_llm_messages(c, user_id)
                    sys_prompt = _build_runtime_prompt(c, user_id, username, session["summary"])
                    ctx_tokens = _estimate_context_tokens(sys_prompt, session, active_msgs)
                    return session, active_msgs, sys_prompt, ctx_tokens

            session, active_msgs, system_prompt, ctx_tokens = await run_in_threadpool(_prepare_prompt_and_msgs)
            last_context_tokens = ctx_tokens

            context_limit = int(cfg.get("context_limit") or CONTEXT_LIMIT_TOKENS)
            if ctx_tokens >= context_limit:
                limit_label = f"{context_limit // 1000}k"
                yield {"type": "status", "text": f"上下文已超 {limit_label}，正在自动压缩历史摘要…"}
                comp = await compact_session(db_path, user_id, cfg=cfg, force=False)
                if comp.get("compacted"):
                    yield {
                        "type": "compacted",
                        "compaction_count": comp["compaction_count"],
                        "context_tokens": comp["context_tokens"],
                        "context_limit": context_limit,
                        "message": f"上下文已自动压缩（第 {comp['compaction_count']} 次）",
                    }
                    session, active_msgs, system_prompt, ctx_tokens = await run_in_threadpool(_prepare_prompt_and_msgs)
                    last_context_tokens = ctx_tokens

            # 仅在本轮 agent-loop 内为已执行的中间助手消息回填内存中的思考内容（数据库永不落盘思考过程）
            if turn_reasoning_by_msg_id:
                for msg in active_msgs:
                    if msg.get("role") == "assistant" and msg.get("id") in turn_reasoning_by_msg_id:
                        cached_reasoning = turn_reasoning_by_msg_id[msg["id"]]
                        if cached_reasoning.get("reasoning_content"):
                            msg["reasoning_content"] = cached_reasoning["reasoning_content"]
                        if cached_reasoning.get("reasoning_details"):
                            msg["reasoning_details"] = cached_reasoning["reasoning_details"]
                        if cached_reasoning.get("thinking_blocks"):
                            msg["thinking_blocks"] = cached_reasoning["thinking_blocks"]

            step_text = ""
            step_calls: list[dict[str, Any]] = []
            step_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
            step_finish_reason = "stop"
            step_saw_reasoning = False
            step_reasoning_content = ""
            step_reasoning_details: list[Any] | None = None
            step_thinking_blocks: list[dict[str, Any]] = []

            async for evt in agent_llm.stream_completion(
                base_url=cfg["base_url"],
                api_key=cfg["api_key"],
                model=cfg["model"],
                system_prompt=system_prompt,
                messages=active_msgs,
                tools=agent_tools.active_tool_schemas(),
                api_format=cfg["api_format"],
                use_proxy=cfg["use_proxy"],
                reasoning_effort=cfg["reasoning_effort"],
            ):
                if evt["type"] == "text_delta":
                    step_text += evt["text"]
                    yield {"type": "text_delta", "text": evt["text"]}
                elif evt["type"] == "done":
                    step_text = evt.get("text") or step_text
                    step_calls = evt.get("tool_calls") or []
                    step_usage = evt.get("usage") or step_usage
                    step_finish_reason = str(evt.get("finish_reason") or "stop")
                    step_saw_reasoning = bool(evt.get("saw_reasoning"))
                    step_reasoning_content = str(evt.get("reasoning_content") or "")
                    step_reasoning_details = evt.get("reasoning_details")
                    step_thinking_blocks = list(evt.get("thinking_blocks") or [])

            reported_total = int(step_usage.get("total_tokens") or 0)
            if reported_total > 0:
                last_context_tokens = reported_total
                def _update_usage():
                    with db.transaction(db_path) as c:
                        c.execute(
                            "UPDATE agent_sessions SET last_prompt_tokens=?, updated_at=? WHERE user_id=?",
                            (reported_total, db.now(), user_id),
                        )
                await run_in_threadpool(_update_usage)

            if step_calls:
                # 保存带 tool_calls 的 assistant 中间消息（不落盘思考内容）
                def _save_assistant_calls():
                    with db.transaction(db_path) as c:
                        cur = c.execute(
                            "INSERT INTO agent_messages(user_id,role,content,tool_calls_json,token_estimate,compacted,created_at) "
                            "VALUES(?,?,?,?,?,0,?)",
                            (
                                user_id,
                                "assistant",
                                step_text,
                                json.dumps(step_calls, ensure_ascii=False),
                                estimate_tokens(step_text) + estimate_tokens(json.dumps(step_calls, ensure_ascii=False)),
                                db.now(),
                            ),
                        )
                        return int(cur.lastrowid)
                asst_step_id = await run_in_threadpool(_save_assistant_calls)
                if step_reasoning_content or step_reasoning_details or step_thinking_blocks:
                    turn_reasoning_by_msg_id[asst_step_id] = {
                        "reasoning_content": step_reasoning_content,
                        "reasoning_details": step_reasoning_details,
                        "thinking_blocks": step_thinking_blocks,
                    }
                    _PENDING_TURN_REASONING[user_id] = dict(turn_reasoning_by_msg_id)
                if step_text.strip():
                    yield {"type": "text_delta", "text": "\n\n"}

                for call in step_calls:
                    tool_name = call["name"]
                    label = TOOL_LABELS.get(tool_name, tool_name)
                    yield {"type": "tool_start", "call_id": call["id"], "name": tool_name, "label": label}

                    result_obj, cards, mutated = await run_in_threadpool(
                        agent_tools.dispatch_tool,
                        db_path,
                        user_id,
                        cfg["write_mode"],
                        tool_name,
                        call.get("arguments") or {},
                    )
                    if mutated:
                        any_mutated = True
                    ok = not (isinstance(result_obj, dict) and result_obj.get("error"))
                    turn_tool_steps.append({"name": tool_name, "label": label, "ok": ok})
                    if cards:
                        turn_cards.extend(cards)

                    result_json = json.dumps(result_obj, ensure_ascii=False)
                    def _save_tool_msg(cid=call["id"], tname=tool_name, rjson=result_json, crds=cards):
                        with db.transaction(db_path) as c:
                            c.execute(
                                "INSERT INTO agent_messages(user_id,role,content,tool_call_id,tool_name,cards_json,token_estimate,compacted,created_at) "
                                "VALUES(?,?,?,?,?,?,?,0,?)",
                                (
                                    user_id,
                                    "tool",
                                    rjson,
                                    cid,
                                    tname,
                                    json.dumps(crds, ensure_ascii=False) if crds else None,
                                    estimate_tokens(rjson),
                                    db.now(),
                                ),
                            )
                    await run_in_threadpool(_save_tool_msg)
                    yield {
                        "type": "tool_end",
                        "call_id": call["id"],
                        "name": tool_name,
                        "label": label,
                        "ok": ok,
                        "cards": cards,
                        "mutated": mutated,
                    }
                continue

            # 无工具调用，校验是否为异常空响应，再保存最终助手回复
            if not step_text.strip():
                logger.warning(
                    "上游模型返回空响应 model=%s finish_reason=%s saw_reasoning=%s has_cards=%s usage=%s",
                    cfg["model"],
                    step_finish_reason,
                    step_saw_reasoning,
                    bool(turn_cards),
                    step_usage,
                )
                if step_saw_reasoning and step_finish_reason in ("length", "max_tokens"):
                    raise DomainError(
                        "上游模型仅输出了思考过程且已达最大长度，未生成最终回复，请重新发送或切换模型",
                        502,
                    )
                raise DomainError(
                    "上游模型未返回任何内容（可能触发限流、超时或空响应），请点击重新发送或切换模型",
                    502,
                )
            final_text = step_text.strip()
            def _save_final():
                with db.transaction(db_path) as c:
                    ts = db.now()
                    hydrated_cards = _hydrate_cards_in_db(c, user_id, turn_cards)
                    cur = c.execute(
                        "INSERT INTO agent_messages(user_id,role,content,cards_json,token_estimate,compacted,created_at) "
                        "VALUES(?,?,?,?,?,0,?)",
                        (
                            user_id,
                            "assistant",
                            final_text,
                            json.dumps(hydrated_cards, ensure_ascii=False) if hydrated_cards else None,
                            estimate_tokens(final_text),
                            ts,
                        ),
                    )
                    msg_id = cur.lastrowid
                    for card in hydrated_cards:
                        if card.get("type") == "pending_action" and card.get("action_id"):
                            c.execute(
                                "UPDATE agent_pending_actions SET message_id=? WHERE id=? AND user_id=?",
                                (msg_id, card["action_id"], user_id),
                            )
                    c.execute("UPDATE agent_sessions SET updated_at=? WHERE user_id=?", (ts, user_id))
                    return msg_id, ts, hydrated_cards

            asst_id, asst_ts, saved_cards = await run_in_threadpool(_save_final)
            _PENDING_TURN_REASONING.pop(user_id, None)
            yield {
                "type": "done",
                "message": {
                    "id": asst_id,
                    "role": "assistant",
                    "content": final_text,
                    "tool_steps": turn_tool_steps,
                    "cards": saved_cards,
                    "created_at": asst_ts,
                },
                "context_tokens": last_context_tokens,
                "context_limit": context_limit,
                "mutated": any_mutated,
            }
            return

        # 超过最大工具迭代次数时的兜底收敛
        fallback_msg = "本轮工具调用步骤较多已暂停，请告诉我是否需要继续深入处理。"
        def _save_limit_msg():
            with db.transaction(db_path) as c:
                ts = db.now()
                cur = c.execute(
                    "INSERT INTO agent_messages(user_id,role,content,cards_json,token_estimate,compacted,created_at) "
                    "VALUES(?,?,?,?,?,0,?)",
                    (
                        user_id,
                        "assistant",
                        fallback_msg,
                        json.dumps(turn_cards, ensure_ascii=False) if turn_cards else None,
                        estimate_tokens(fallback_msg),
                        ts,
                    ),
                )
                return cur.lastrowid, ts

        asst_id, asst_ts = await run_in_threadpool(_save_limit_msg)
        _PENDING_TURN_REASONING.pop(user_id, None)
        yield {"type": "text_delta", "text": fallback_msg}
        yield {
            "type": "done",
            "message": {
                "id": asst_id,
                "role": "assistant",
                "content": fallback_msg,
                "tool_steps": turn_tool_steps,
                "cards": turn_cards,
                "created_at": asst_ts,
            },
            "context_tokens": last_context_tokens,
            "context_limit": int(cfg.get("context_limit") or CONTEXT_LIMIT_TOKENS),
            "mutated": any_mutated,
        }
