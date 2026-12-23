"""Session 认证的 Agent HTTP 与 SSE 接口。"""
from __future__ import annotations

import json
import logging
import re
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import Field, field_validator
from starlette.concurrency import run_in_threadpool

from . import agent_crypto, agent_llm, agent_prompts, agent_runtime, agent_tools, db
from .models import DomainError, Input, safe_text

logger = logging.getLogger("finance_manager.agent")


class AgentConfigIn(Input):
    model: str = Field(default="", max_length=200)
    write_mode: Literal["smart", "confirm_all", "auto_all"] = "smart"
    context_limit: int = Field(default=200000, ge=16000, le=1000000)
    reasoning_effort: Literal["", "none", "low", "medium", "high"] | None = None


class TestConnectionIn(Input):
    model: str | None = Field(default=None, max_length=200)


class ChatImageIn(Input):
    media_type: Literal["image/jpeg", "image/png", "image/webp", "image/gif"]
    data: str = Field(min_length=16, max_length=6_000_000)
    name: str = Field(default="", max_length=120)


class ChatIn(Input):
    message: str = Field(default="", max_length=30000)
    images: list[ChatImageIn] = Field(default_factory=list, max_length=4)
    active_ledger_id: str | None = Field(default=None, max_length=80)
    retry_last: bool = False


class MemoryIn(Input):
    category: Literal["habit", "mapping", "budget", "note"] = "habit"
    content: str = Field(min_length=1, max_length=300)
    _text = field_validator("content")(safe_text)


class SkillIn(Input):
    name: str = Field(min_length=2, max_length=60)
    description: str = Field(min_length=1, max_length=300)
    instructions: str = Field(min_length=1, max_length=12000)
    enabled: bool = True

    @field_validator("name")
    @classmethod
    def valid_skill_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not re.fullmatch(r"[A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff_.-]{1,59}", cleaned):
            raise ValueError("Skill 名称须为 2–60 位中英文、数字、下划线或短横线")
        return cleaned


def _format_sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _get_config_row_from_db(path: str, user_id: str) -> dict | None:
    with db.reading(path) as c:
        row = c.execute("SELECT * FROM agent_configs WHERE user_id=?", (user_id,)).fetchone()
        return dict(row) if row else None


def build_public_config(row: dict | None) -> dict:
    env_cfg = agent_crypto.load_server_llm_defaults()
    web_cfg = agent_crypto.load_web_search_settings()
    default_model = str(env_cfg["model"] or "")
    custom_model = str(row["model"] or "").strip() if row else ""
    effective_model = custom_model or default_model
    default_effort = str(env_cfg.get("reasoning_effort") or "")
    custom_effort = agent_crypto.normalize_reasoning_effort(
        str(row["reasoning_effort"] or "") if (row and "reasoning_effort" in row) else ""
    )
    effective_effort = custom_effort or default_effort
    use_proxy = bool(env_cfg["use_proxy"])
    return {
        "configured": bool(env_cfg["available"] and effective_model),
        "env_ready": bool(env_cfg["available"]),
        "config_error": str(env_cfg["error"] or ""),
        "base_url": str(env_cfg["base_url"] or ""),
        "api_format": str(env_cfg["api_format"] or "auto"),
        "model": effective_model,
        "default_model": default_model,
        "reasoning_effort": effective_effort,
        "reasoning_effort_override": custom_effort,
        "default_reasoning_effort": default_effort,
        "has_key": bool(env_cfg["has_key"]),
        "key_hint": str(env_cfg["key_hint"] or ""),
        "use_proxy": use_proxy,
        "write_mode": str(row["write_mode"]) if (row and row["write_mode"]) else "smart",
        "context_limit": int(row["context_limit"] or agent_runtime.CONTEXT_LIMIT_TOKENS)
        if row
        else agent_runtime.CONTEXT_LIMIT_TOKENS,
        "allow_local_llm": agent_crypto.allow_local_llm(),
        "proxy_default": agent_crypto.resolve_proxy_url(True),
        "web_search_enabled": bool(web_cfg["enabled"]),
        "web_search_provider": str(web_cfg["provider"]),
        "web_search_has_key": bool(web_cfg["has_key"]),
        "web_search_key_hint": str(web_cfg["key_hint"] or ""),
        "web_search_error": str(web_cfg["error"] or ""),
        "updated_at": row["updated_at"] if row else None,
    }


def get_public_config(path: str, user_id: str) -> dict:
    return build_public_config(_get_config_row_from_db(path, user_id))


def router(path: str, authorize):
    api = APIRouter(prefix="/api/agent", tags=["AI 助手"], dependencies=[Depends(authorize)])

    def _get_config_row(user_id: str):
        return _get_config_row_from_db(path, user_id)

    def _public_config(row: dict | None) -> dict:
        return build_public_config(row)

    def _require_env_credentials():
        env_cfg = agent_crypto.load_server_llm_defaults()
        if env_cfg["error"]:
            raise DomainError(f".env 中的 LLM_BASE_URL 配置无效：{env_cfg['error']}", 400)
        if not env_cfg["available"]:
            raise DomainError("请先在本地 .env 文件中配置 LLM_BASE_URL 与 LLM_API_KEY", 400)
        return (
            str(env_cfg["base_url"]),
            str(env_cfg["api_key"]),
            str(env_cfg["api_format"]),
            bool(env_cfg["use_proxy"]),
            str(env_cfg["model"] or ""),
        )

    @api.get("/config")
    def get_config(request: Request):
        return _public_config(_get_config_row(request.state.user["id"]))

    @api.put("/config")
    def update_config(request: Request, data: AgentConfigIn):
        user_id = request.state.user["id"]
        env_cfg = agent_crypto.load_server_llm_defaults()
        default_model = str(env_cfg["model"] or "").strip()
        requested_model = data.model.strip()
        stored_model = "" if (not requested_model or requested_model == default_model) else requested_model

        with db.transaction(path) as c:
            existing_effort = ""
            if data.reasoning_effort is None:
                prev = c.execute(
                    "SELECT reasoning_effort FROM agent_configs WHERE user_id=?",
                    (user_id,),
                ).fetchone()
                existing_effort = str(prev["reasoning_effort"] or "") if prev else ""
            stored_effort = existing_effort if data.reasoning_effort is None else data.reasoning_effort
            ts = db.now()
            c.execute(
                """INSERT INTO agent_configs
                   (user_id,base_url,api_format,model,key_nonce,key_ciphertext,key_hint,use_proxy,write_mode,context_limit,reasoning_effort,updated_at)
                   VALUES(?, '', 'auto', ?, NULL, NULL, '', 0, ?, ?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET
                     base_url='',
                     api_format='auto',
                     model=excluded.model,
                     key_nonce=NULL,
                     key_ciphertext=NULL,
                     key_hint='',
                     use_proxy=0,
                     write_mode=excluded.write_mode,
                     context_limit=excluded.context_limit,
                     reasoning_effort=excluded.reasoning_effort,
                     updated_at=excluded.updated_at""",
                (
                    user_id,
                    stored_model,
                    data.write_mode,
                    data.context_limit,
                    stored_effort,
                    ts,
                ),
            )
            saved = dict(c.execute("SELECT * FROM agent_configs WHERE user_id=?", (user_id,)).fetchone())
        return _public_config(saved)

    @api.post("/config/models")
    async def fetch_models(request: Request):
        url, key, fmt, use_proxy, _ = await run_in_threadpool(_require_env_credentials)
        models = await agent_llm.list_models(url, key, api_format=fmt, use_proxy=use_proxy)
        return {"models": models, "detected_format": agent_llm.detect_api_format(url, fmt)}

    @api.post("/config/test")
    async def test_connection(request: Request, data: TestConnectionIn | None = None):
        user_id = request.state.user["id"]
        url, key, fmt, use_proxy, default_model = await run_in_threadpool(_require_env_credentials)
        existing = await run_in_threadpool(_get_config_row, user_id)
        requested = (data.model if data and data.model else "").strip()
        saved_model = str(existing["model"] or "").strip() if existing else ""
        model = requested or saved_model or default_model
        if not model:
            raise DomainError("请在 .env（LLM_MODEL）或设置中指定要测试的模型名称")
        res = await agent_llm.complete_text(
            base_url=url,
            api_key=key,
            model=model,
            system_prompt="Reply with OK only.",
            messages=[{"role": "user", "content": "ping"}],
            api_format=fmt,
            use_proxy=use_proxy,
            temperature=0.0,
            max_tokens=16,
        )
        return {
            "ok": True,
            "model": model,
            "detected_format": agent_llm.detect_api_format(url, fmt),
            "reply": (res.get("text") or "OK")[:80],
        }

    @api.get("/session")
    def session_state(
        request: Request,
        active_ledger_id: str | None = None,
        limit: int = Query(30, ge=5, le=100),
        before_id: int | None = Query(None, ge=1),
        since_id: int | None = Query(None, ge=1),
        known_compaction_count: int | None = Query(None, ge=0),
    ):
        user = request.state.user
        if since_id is not None and before_id is None:
            return agent_runtime.get_session_delta(
                path,
                user["id"],
                user["username"],
                since_id,
                known_compaction_count=known_compaction_count,
                active_ledger_id=active_ledger_id,
                limit=limit,
            )
        return agent_runtime.get_session_view(
            path,
            user["id"],
            user["username"],
            active_ledger_id,
            limit=limit,
            before_id=before_id,
        )

    @api.get("/messages/{message_id}/images/{image_index}")
    def get_message_image(request: Request, message_id: int, image_index: int):
        raw, media_type = agent_runtime.get_message_image(
            path, request.state.user["id"], message_id, image_index
        )
        return Response(
            content=raw,
            media_type=media_type,
            headers={
                "Cache-Control": "private, max-age=31536000, immutable",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @api.post("/chat")
    async def chat_stream(request: Request, data: ChatIn):
        user = request.state.user
        # 先快速校验配置存在，这样未配置时直接返回清晰的 400 JSON 而非空白流
        await run_in_threadpool(agent_runtime.load_decrypted_config, path, user["id"])

        async def event_generator():
            try:
                async for event in agent_runtime.run_chat_stream(
                    path,
                    user,
                    data.message,
                    data.active_ledger_id,
                    retry_last=data.retry_last,
                    images=[img.model_dump() for img in data.images],
                ):
                    yield _format_sse(event)
            except DomainError as exc:
                logger.warning("Agent 对话失败 user=%s: %s", user["username"], exc.message)
                yield _format_sse({"type": "error", "message": exc.message})
            except Exception:
                logger.exception("Agent 对话发生未预期异常 user=%s", user["username"])
                yield _format_sse({"type": "error", "message": "处理请求时发生内部异常，请检查模型配置后重试"})

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @api.post("/session/compact")
    async def manual_compact(request: Request):
        user_id = request.state.user["id"]
        return await agent_runtime.compact_session(path, user_id, force=True)

    @api.post("/session/reset")
    def manual_reset(request: Request):
        return agent_runtime.reset_session(path, request.state.user["id"])

    @api.post("/actions/{action_id}/confirm")
    def confirm_action(request: Request, action_id: str):
        return agent_tools.execute_pending_action(path, request.state.user["id"], action_id)

    @api.post("/actions/{action_id}/cancel")
    def cancel_action(request: Request, action_id: str):
        return agent_tools.cancel_pending_action(path, request.state.user["id"], action_id)

    @api.get("/memories")
    def list_memories(request: Request):
        with db.reading(path) as c:
            rows = c.execute(
                "SELECT id,category,content,created_at,updated_at FROM agent_memories WHERE user_id=? ORDER BY updated_at DESC",
                (request.state.user["id"],),
            ).fetchall()
        return {"items": [dict(r) for r in rows]}

    @api.post("/memories", status_code=201)
    def add_memory(request: Request, data: MemoryIn):
        user_id = request.state.user["id"]
        with db.transaction(path) as c:
            if c.execute("SELECT COUNT(*) FROM agent_memories WHERE user_id=?", (user_id,)).fetchone()[0] >= 50:
                raise DomainError("长期记忆最多保存 50 条，请先清理旧条目")
            item = {
                "id": str(uuid4()),
                "user_id": user_id,
                "category": data.category,
                "content": data.content.strip(),
                "created_at": db.now(),
                "updated_at": db.now(),
            }
            c.execute(
                "INSERT INTO agent_memories(id,user_id,category,content,created_at,updated_at) "
                "VALUES(:id,:user_id,:category,:content,:created_at,:updated_at)",
                item,
            )
        item.pop("user_id", None)
        return item

    @api.delete("/memories/{memory_id}")
    def remove_memory(request: Request, memory_id: str):
        with db.transaction(path) as c:
            cur = c.execute(
                "DELETE FROM agent_memories WHERE id=? AND user_id=?",
                (memory_id, request.state.user["id"]),
            )
        if cur.rowcount == 0:
            raise DomainError("记忆不存在", 404)
        return {"ok": True}

    @api.get("/skills")
    def list_skills(request: Request):
        with db.reading(path) as c:
            return {"items": agent_prompts.all_skills(c, request.state.user["id"])}

    @api.post("/skills", status_code=201)
    def create_skill(request: Request, data: SkillIn):
        user_id = request.state.user["id"]
        builtin_names = {s["name"].lower() for s in agent_prompts.builtin_skills()}
        if data.name.lower() in builtin_names:
            raise DomainError("自定义 Skill 名称不能与内置 Skill 重名", 409)
        with db.transaction(path) as c:
            if c.execute("SELECT COUNT(*) FROM agent_custom_skills WHERE user_id=?", (user_id,)).fetchone()[0] >= 20:
                raise DomainError("最多创建 20 个自定义 Skill")
            if c.execute(
                "SELECT 1 FROM agent_custom_skills WHERE user_id=? AND name=?", (user_id, data.name)
            ).fetchone():
                raise DomainError("已存在同名自定义 Skill", 409)
            item = {
                "id": str(uuid4()),
                "user_id": user_id,
                "name": data.name,
                "description": data.description.strip(),
                "instructions": data.instructions.strip(),
                "enabled": int(data.enabled),
                "updated_at": db.now(),
            }
            c.execute(
                "INSERT INTO agent_custom_skills(id,user_id,name,description,instructions,enabled,updated_at) "
                "VALUES(:id,:user_id,:name,:description,:instructions,:enabled,:updated_at)",
                item,
            )
        return {**item, "enabled": bool(item["enabled"]), "builtin": False, "title": item["name"]}

    @api.put("/skills/{skill_id}")
    def update_skill(request: Request, skill_id: str, data: SkillIn):
        user_id = request.state.user["id"]
        builtin_names = {s["name"].lower() for s in agent_prompts.builtin_skills()}
        if data.name.lower() in builtin_names:
            raise DomainError("自定义 Skill 名称不能与内置 Skill 重名", 409)
        with db.transaction(path) as c:
            row = c.execute(
                "SELECT * FROM agent_custom_skills WHERE id=? AND user_id=?", (skill_id, user_id)
            ).fetchone()
            if row is None:
                raise DomainError("自定义 Skill 不存在", 404)
            dup = c.execute(
                "SELECT id FROM agent_custom_skills WHERE user_id=? AND name=? AND id<>?",
                (user_id, data.name, skill_id),
            ).fetchone()
            if dup:
                raise DomainError("已存在同名自定义 Skill", 409)
            ts = db.now()
            c.execute(
                "UPDATE agent_custom_skills SET name=?, description=?, instructions=?, enabled=?, updated_at=? "
                "WHERE id=? AND user_id=?",
                (data.name, data.description.strip(), data.instructions.strip(), int(data.enabled), ts, skill_id, user_id),
            )
        return {
            "id": skill_id,
            "name": data.name,
            "title": data.name,
            "description": data.description.strip(),
            "instructions": data.instructions.strip(),
            "enabled": data.enabled,
            "builtin": False,
            "updated_at": ts,
        }

    @api.delete("/skills/{skill_id}")
    def delete_skill(request: Request, skill_id: str):
        with db.transaction(path) as c:
            cur = c.execute(
                "DELETE FROM agent_custom_skills WHERE id=? AND user_id=?",
                (skill_id, request.state.user["id"]),
            )
        if cur.rowcount == 0:
            raise DomainError("自定义 Skill 不存在", 404)
        return {"ok": True}

    return api
