"""Session 认证的 Agent HTTP 与 SSE 接口。"""
from __future__ import annotations

import json
import re
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import Field, SecretStr, field_validator
from starlette.concurrency import run_in_threadpool

from . import agent_crypto, agent_llm, agent_prompts, agent_runtime, agent_tools, db
from .models import DomainError, Input, safe_text


class AgentConfigIn(Input):
    base_url: str = Field(min_length=1, max_length=500)
    api_format: Literal["auto", "openai", "anthropic"] = "auto"
    model: str = Field(default="", max_length=200)
    api_key: SecretStr | None = None
    clear_key: bool = False
    use_proxy: bool = False
    write_mode: Literal["smart", "confirm_all", "auto_all"] = "smart"
    context_limit: int = Field(default=200000, ge=16000, le=1000000)


class ModelListIn(Input):
    base_url: str | None = Field(default=None, max_length=500)
    api_format: Literal["auto", "openai", "anthropic"] | None = None
    api_key: SecretStr | None = None
    use_proxy: bool | None = None


class TestConnectionIn(Input):
    base_url: str | None = Field(default=None, max_length=500)
    api_format: Literal["auto", "openai", "anthropic"] | None = None
    model: str | None = Field(default=None, max_length=200)
    api_key: SecretStr | None = None
    use_proxy: bool | None = None


class ChatIn(Input):
    message: str = Field(min_length=1, max_length=30000)
    active_ledger_id: str | None = Field(default=None, max_length=80)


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


def router(path: str, authorize):
    api = APIRouter(prefix="/api/agent", tags=["AI 助手"], dependencies=[Depends(authorize)])

    def _get_config_row(user_id: str):
        with db.reading(path) as c:
            row = c.execute("SELECT * FROM agent_configs WHERE user_id=?", (user_id,)).fetchone()
            return dict(row) if row else None

    def _public_config(row: dict | None) -> dict:
        if not row:
            return {
                "configured": False,
                "base_url": "",
                "api_format": "auto",
                "model": "",
                "has_key": False,
                "key_hint": "",
                "use_proxy": False,
                "write_mode": "smart",
                "context_limit": agent_runtime.CONTEXT_LIMIT_TOKENS,
                "allow_local_llm": agent_crypto.allow_local_llm(),
                "proxy_default": agent_crypto.resolve_proxy_url(True),
                "updated_at": None,
            }
        has_key = bool(row["key_nonce"] and row["key_ciphertext"])
        return {
            "configured": bool(row["base_url"] and row["model"] and has_key),
            "base_url": row["base_url"],
            "api_format": row["api_format"],
            "model": row["model"],
            "has_key": has_key,
            "key_hint": row["key_hint"] if has_key else "",
            "use_proxy": bool(row["use_proxy"]),
            "write_mode": row["write_mode"],
            "context_limit": int(row["context_limit"] or agent_runtime.CONTEXT_LIMIT_TOKENS),
            "allow_local_llm": agent_crypto.allow_local_llm(),
            "proxy_default": agent_crypto.resolve_proxy_url(True),
            "updated_at": row["updated_at"],
        }

    def _resolve_transient_credentials(user_id: str, base_url: str | None, api_key: SecretStr | None,
                                       api_format: str | None, use_proxy: bool | None):
        existing = _get_config_row(user_id)
        final_use_proxy = bool(use_proxy) if use_proxy is not None else bool(existing["use_proxy"] if existing else False)
        raw_url = (base_url or (existing["base_url"] if existing else "")).strip()
        normalized_url, new_origin = agent_crypto.validate_provider_url(raw_url, use_proxy=final_use_proxy, resolve_dns=False)
        final_format = api_format or (existing["api_format"] if existing else "auto")

        supplied_key = api_key.get_secret_value().strip() if api_key else ""
        if supplied_key:
            final_key = supplied_key
        else:
            if not existing or not existing["key_ciphertext"]:
                raise DomainError("请填写 API Key")
            old_origin = agent_crypto.origin_of_url(existing["base_url"]) if existing["base_url"] else ""
            if old_origin and old_origin != new_origin:
                raise DomainError("更换接口域名时须重新填写 API Key，防止旧密钥发往新地址")
            final_key = agent_crypto.decrypt_secret(path, user_id, existing["key_nonce"], existing["key_ciphertext"])
        return normalized_url, final_key, final_format, final_use_proxy

    @api.get("/config")
    def get_config(request: Request):
        return _public_config(_get_config_row(request.state.user["id"]))

    @api.put("/config")
    def update_config(request: Request, data: AgentConfigIn):
        user_id = request.state.user["id"]
        normalized_url, new_origin = agent_crypto.validate_provider_url(
            data.base_url, use_proxy=data.use_proxy, resolve_dns=False
        )
        supplied_key = data.api_key.get_secret_value().strip() if data.api_key else ""
        model_name = data.model.strip()

        with db.transaction(path) as c:
            old = c.execute("SELECT * FROM agent_configs WHERE user_id=?", (user_id,)).fetchone()
            old_has_key = bool(old and old["key_nonce"] and old["key_ciphertext"])
            old_origin = agent_crypto.origin_of_url(old["base_url"]) if (old and old["base_url"]) else ""

            if data.clear_key:
                nonce, ciphertext, hint = None, None, ""
            elif supplied_key:
                nonce, ciphertext = agent_crypto.encrypt_secret(path, user_id, supplied_key)
                hint = agent_crypto.mask_key(supplied_key)
            else:
                if old_has_key and old_origin and old_origin != new_origin:
                    raise DomainError("更换接口域名时须重新填写 API Key（或勾选清除旧密钥），防止已存密钥发往新地址")
                nonce = old["key_nonce"] if old else None
                ciphertext = old["key_ciphertext"] if old else None
                hint = old["key_hint"] if old else ""

            ts = db.now()
            c.execute(
                """INSERT INTO agent_configs
                   (user_id,base_url,api_format,model,key_nonce,key_ciphertext,key_hint,use_proxy,write_mode,context_limit,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(user_id) DO UPDATE SET
                     base_url=excluded.base_url,
                     api_format=excluded.api_format,
                     model=excluded.model,
                     key_nonce=excluded.key_nonce,
                     key_ciphertext=excluded.key_ciphertext,
                     key_hint=excluded.key_hint,
                     use_proxy=excluded.use_proxy,
                     write_mode=excluded.write_mode,
                     context_limit=excluded.context_limit,
                     updated_at=excluded.updated_at""",
                (
                    user_id,
                    normalized_url,
                    data.api_format,
                    model_name,
                    nonce,
                    ciphertext,
                    hint,
                    int(data.use_proxy),
                    data.write_mode,
                    data.context_limit,
                    ts,
                ),
            )
            saved = dict(c.execute("SELECT * FROM agent_configs WHERE user_id=?", (user_id,)).fetchone())
        return _public_config(saved)

    @api.delete("/config/key")
    def clear_config_key(request: Request):
        user_id = request.state.user["id"]
        with db.transaction(path) as c:
            c.execute(
                "UPDATE agent_configs SET key_nonce=NULL, key_ciphertext=NULL, key_hint='', updated_at=? WHERE user_id=?",
                (db.now(), user_id),
            )
            row = c.execute("SELECT * FROM agent_configs WHERE user_id=?", (user_id,)).fetchone()
        return _public_config(dict(row) if row else None)

    @api.post("/config/models")
    async def fetch_models(request: Request, data: ModelListIn):
        user_id = request.state.user["id"]
        url, key, fmt, use_proxy = await run_in_threadpool(
            _resolve_transient_credentials, user_id, data.base_url, data.api_key, data.api_format, data.use_proxy
        )
        models = await agent_llm.list_models(url, key, api_format=fmt, use_proxy=use_proxy)
        return {"models": models, "detected_format": agent_llm.detect_api_format(url, fmt)}

    @api.post("/config/test")
    async def test_connection(request: Request, data: TestConnectionIn):
        user_id = request.state.user["id"]
        url, key, fmt, use_proxy = await run_in_threadpool(
            _resolve_transient_credentials, user_id, data.base_url, data.api_key, data.api_format, data.use_proxy
        )
        existing = await run_in_threadpool(_get_config_row, user_id)
        model = (data.model or (existing["model"] if existing else "")).strip()
        if not model:
            raise DomainError("请填写或选择要测试的模型名称")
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
    def session_state(request: Request, active_ledger_id: str | None = None):
        user = request.state.user
        return agent_runtime.get_session_view(path, user["id"], user["username"], active_ledger_id)

    @api.post("/chat")
    async def chat_stream(request: Request, data: ChatIn):
        user = request.state.user
        # 先快速校验配置存在，这样未配置时直接返回清晰的 400 JSON 而非空白流
        await run_in_threadpool(agent_runtime.load_decrypted_config, path, user["id"])

        async def event_generator():
            try:
                async for event in agent_runtime.run_chat_stream(
                    path, user, data.message, data.active_ledger_id
                ):
                    yield _format_sse(event)
            except DomainError as exc:
                yield _format_sse({"type": "error", "message": exc.message})
            except Exception:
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
