"""统一 LLM 客户端：自动适配 OpenAI 兼容协议与 Anthropic Messages 协议（流式 + Tool Calling）。"""
from __future__ import annotations

from collections.abc import AsyncIterator
import json
import logging
from typing import Any
from urllib.parse import urlsplit

import httpx

from . import agent_crypto
from .models import DomainError

logger = logging.getLogger("finance_manager.agent")

CONNECT_TIMEOUT = 20.0
READ_TIMEOUT = 120.0


def detect_api_format(base_url: str, configured: str = "auto") -> str:
    if configured in ("openai", "anthropic"):
        return configured
    parsed = urlsplit(base_url.strip())
    host = (parsed.hostname or "").lower()
    path = parsed.path.rstrip("/").lower()
    if "anthropic.com" in host or path.endswith("/messages"):
        return "anthropic"
    return "openai"


def _openai_endpoints(base_url: str) -> tuple[str, str]:
    clean = base_url.rstrip("/")
    parsed = urlsplit(clean)
    path = parsed.path.rstrip("/")
    if path.endswith("/chat/completions"):
        return clean, clean[: -len("/chat/completions")] + "/models"
    if not path:
        return f"{clean}/v1/chat/completions", f"{clean}/v1/models"
    return f"{clean}/chat/completions", f"{clean}/models"


def _anthropic_endpoints(base_url: str) -> tuple[str, str]:
    clean = base_url.rstrip("/")
    parsed = urlsplit(clean)
    path = parsed.path.rstrip("/")
    if path.endswith("/messages"):
        return clean, clean[: -len("/messages")] + "/models"
    if not path:
        return f"{clean}/v1/messages", f"{clean}/v1/models"
    return f"{clean}/messages", f"{clean}/models"


def _http_client(use_proxy: bool) -> httpx.AsyncClient:
    proxy = agent_crypto.resolve_proxy_url(use_proxy)
    return httpx.AsyncClient(
        follow_redirects=False,
        timeout=httpx.Timeout(connect=CONNECT_TIMEOUT, read=READ_TIMEOUT, write=30.0, pool=10.0),
        proxy=proxy,
        trust_env=False,
    )


def _headers(api_format: str, api_key: str) -> dict[str, str]:
    if api_format == "anthropic":
        return {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def _extract_stream_error(payload: dict[str, Any], api_key: str) -> str:
    err = payload.get("error")
    detail = ""
    code = ""
    if isinstance(err, dict):
        detail = str(err.get("message") or err.get("detail") or err.get("type") or "")
        code = str(err.get("code") or err.get("status") or "")
    elif isinstance(err, str):
        detail = err
    elif payload.get("message"):
        detail = str(payload["message"])
    cleaned = agent_crypto.sanitize_error(detail or "上游模型返回流式错误", api_key)
    prefix = f"（错误码 {code}）" if code else ""
    return f"上游模型返回错误{prefix}：{cleaned}"
def _extract_http_error(status: int, body_text: str, api_key: str) -> str:
    detail = ""
    try:
        data = json.loads(body_text)
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict):
                detail = str(err.get("message") or err.get("type") or "")
            elif isinstance(err, str):
                detail = err
            elif "message" in data:
                detail = str(data["message"])
            elif "detail" in data:
                detail = str(data["detail"])
    except Exception:
        detail = body_text[:240]
    cleaned = agent_crypto.sanitize_error(detail, api_key)
    if status in (401, 403):
        return f"认证失败（HTTP {status}），请检查 API Key 或权限：{cleaned}"
    if status == 404:
        return f"接口地址或模型不存在（HTTP 404）：{cleaned}"
    if status == 429:
        return f"模型服务限流或余额不足（HTTP 429）：{cleaned}"
    if 300 <= status < 400:
        return f"上游返回了重定向（HTTP {status}），出于凭据安全已拦截，请填写最终的 HTTPS 接口地址"
    if status == 400:
        lower = cleaned.lower()
        if any(k in lower for k in ("image_url", "vision", "multimodal", "does not support image", "image input", "unknown variant")):
            return f"上游模型返回错误（HTTP 400）：{cleaned}（提示：当前模型可能不支持图片识别，请在「设置」中切换支持视觉的多模态模型后点击「重新发送」）"
    return f"上游模型返回错误（HTTP {status}）：{cleaned}"


async def list_models(
    base_url: str,
    api_key: str,
    *,
    api_format: str = "auto",
    use_proxy: bool = False,
) -> list[str]:
    normalized, _ = agent_crypto.validate_provider_url(base_url, use_proxy=use_proxy)
    fmt = detect_api_format(normalized, api_format)
    _, models_url = _anthropic_endpoints(normalized) if fmt == "anthropic" else _openai_endpoints(normalized)
    try:
        async with _http_client(use_proxy) as client:
            resp = await client.get(models_url, headers=_headers(fmt, api_key))
    except httpx.HTTPError as exc:
        raise DomainError(f"无法连接模型服务：{agent_crypto.sanitize_error(str(exc), api_key)}", 502) from exc
    if resp.status_code >= 300:
        raise DomainError(_extract_http_error(resp.status_code, resp.text, api_key), 502)
    try:
        payload = resp.json()
    except Exception as exc:
        raise DomainError("模型列表响应不是有效 JSON，请确认 Base URL 是否正确", 502) from exc
    raw_items = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(raw_items, list):
        raise DomainError("上游未返回标准模型列表，可直接手动输入模型名", 502)
    ids: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        model_id = item.get("id") if isinstance(item, dict) else (item if isinstance(item, str) else None)
        if isinstance(model_id, str) and model_id.strip() and model_id not in seen:
            seen.add(model_id)
            ids.append(model_id.strip())
    return sorted(ids)


def _to_openai_messages(system_prompt: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    if system_prompt:
        result.append({"role": "system", "content": system_prompt})
    for msg in messages:
        role = msg["role"]
        if role == "user":
            images = msg.get("images") or []
            if images:
                parts: list[dict[str, Any]] = []
                text = msg.get("content") or ""
                if text:
                    parts.append({"type": "text", "text": text})
                for img in images:
                    media_type = img.get("media_type") or "image/jpeg"
                    b64 = img.get("data") or ""
                    if b64:
                        parts.append({
                            "type": "image_url",
                            "image_url": {"url": f"data:{media_type};base64,{b64}"},
                        })
                result.append({"role": "user", "content": parts or (msg.get("content") or "")})
            else:
                result.append({"role": "user", "content": msg.get("content") or ""})
        elif role == "assistant":
            entry: dict[str, Any] = {"role": "assistant", "content": msg.get("content") or ""}
            if msg.get("reasoning_content"):
                entry["reasoning_content"] = msg["reasoning_content"]
            if msg.get("reasoning_details"):
                entry["reasoning_details"] = msg["reasoning_details"]
            if msg.get("tool_calls"):
                entry["tool_calls"] = [
                    {
                        "id": tc["id"],
                        "type": "function",
                        "function": {
                            "name": tc["name"],
                            "arguments": tc["arguments"] if isinstance(tc["arguments"], str) else json.dumps(tc["arguments"], ensure_ascii=False),
                        },
                    }
                    for tc in msg["tool_calls"]
                ]
            result.append(entry)
        elif role == "tool":
            result.append({
                "role": "tool",
                "tool_call_id": msg.get("tool_call_id") or "",
                "content": msg.get("content") or "",
            })
    return result


def _to_anthropic_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for msg in messages:
        role = msg["role"]
        if role == "user":
            blocks: list[dict[str, Any]] = []
            for img in msg.get("images") or []:
                b64 = img.get("data") or ""
                if b64:
                    blocks.append({
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": img.get("media_type") or "image/jpeg",
                            "data": b64,
                        },
                    })
            blocks.append({"type": "text", "text": msg.get("content") or " "})
            if result and result[-1]["role"] == "user":
                result[-1]["content"].extend(blocks)
            else:
                result.append({"role": "user", "content": blocks})
        elif role == "assistant":
            blocks: list[dict[str, Any]] = []
            for tb in msg.get("thinking_blocks") or []:
                if isinstance(tb, dict) and tb.get("type") in ("thinking", "redacted_thinking"):
                    blocks.append(dict(tb))
            if msg.get("content"):
                blocks.append({"type": "text", "text": msg["content"]})
            for tc in msg.get("tool_calls") or []:
                args = tc["arguments"]
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except Exception:
                        args = {}
                blocks.append({
                    "type": "tool_use",
                    "id": tc["id"],
                    "name": tc["name"],
                    "input": args if isinstance(args, dict) else {},
                })
            if blocks:
                if not result:
                    result.append({"role": "user", "content": [{"type": "text", "text": "（系统同步了快捷指令记录，请知悉）"}]})
                if result[-1]["role"] == "assistant":
                    result[-1]["content"].extend(blocks)
                else:
                    result.append({"role": "assistant", "content": blocks})
        elif role == "tool":
            block = {
                "type": "tool_result",
                "tool_use_id": msg.get("tool_call_id") or "",
                "content": msg.get("content") or "",
            }
            if result and result[-1]["role"] == "user":
                result[-1]["content"].append(block)
            else:
                result.append({"role": "user", "content": [block]})
    return result


def _to_anthropic_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    converted = []
    for item in tools:
        fn = item.get("function") or item
        converted.append({
            "name": fn["name"],
            "description": fn.get("description", ""),
            "input_schema": fn.get("parameters", {"type": "object", "properties": {}}),
        })
    return converted


def _parse_args(raw: str) -> dict[str, Any]:
    if not raw or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    except Exception:
        return {"_raw": raw}


async def stream_completion(
    *,
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    api_format: str = "auto",
    use_proxy: bool = False,
    temperature: float = 0.2,
    max_tokens: int = 4096,
    reasoning_effort: str = "",
) -> AsyncIterator[dict[str, Any]]:
    if not model.strip():
        raise DomainError("请先在设置中配置或选择模型名称（Model）", 400)
    normalized, _ = agent_crypto.validate_provider_url(base_url, use_proxy=use_proxy)
    fmt = detect_api_format(normalized, api_format)
    effort = agent_crypto.normalize_reasoning_effort(reasoning_effort)
    if fmt == "anthropic":
        async for event in _stream_anthropic(
            normalized,
            api_key,
            model.strip(),
            system_prompt,
            messages,
            tools or [],
            use_proxy,
            temperature,
            max_tokens,
            effort,
        ):
            yield event
    else:
        async for event in _stream_openai(
            normalized,
            api_key,
            model.strip(),
            system_prompt,
            messages,
            tools or [],
            use_proxy,
            temperature,
            max_tokens,
            effort,
        ):
            yield event


async def _stream_openai(
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    use_proxy: bool,
    temperature: float,
    max_tokens: int,
    reasoning_effort: str = "",
) -> AsyncIterator[dict[str, Any]]:
    chat_url, _ = _openai_endpoints(base_url)
    body: dict[str, Any] = {
        "model": model,
        "messages": _to_openai_messages(system_prompt, messages),
        "stream": True,
        "stream_options": {"include_usage": True},
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if reasoning_effort:
        body["reasoning_effort"] = reasoning_effort
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"

    headers = _headers("openai", api_key)
    headers["Accept"] = "text/event-stream"

    async with _http_client(use_proxy) as client:
        for _attempt in range(4):
            try:
                async with client.stream("POST", chat_url, headers=headers, json=body) as resp:
                    if resp.status_code == 400:
                        raw_err = (await resp.aread()).decode("utf-8", errors="replace")
                        err_l = raw_err.lower()
                        if "stream_options" in body and "stream_options" in err_l:
                            body.pop("stream_options", None)
                            continue
                        if "temperature" in body and "temperature" in err_l:
                            # 部分推理模型在开启 reasoning_effort 时禁止传入自定义 temperature，优先移除 temperature 保留思考强度
                            body.pop("temperature", None)
                            continue
                        if "reasoning_effort" in body and (
                            "reasoning_effort" in err_l
                            or (
                                "reasoning" in err_l
                                and any(
                                    k in err_l
                                    for k in ("unsupported", "invalid", "unknown", "unrecognized", "not allowed", "not supported")
                                )
                            )
                        ):
                            logger.info(
                                "上游模型 %s 不支持 reasoning_effort=%s，自动回退为模型默认思考强度",
                                model,
                                body.get("reasoning_effort"),
                            )
                            body.pop("reasoning_effort", None)
                            continue
                        if "stream_options" in body and ("unrecognized" in err_l or "extra" in err_l):
                            body.pop("stream_options", None)
                            continue
                        if "reasoning_effort" in body and ("unrecognized" in err_l or "extra" in err_l):
                            logger.info(
                                "上游模型 %s 拒绝额外参数 reasoning_effort=%s，自动回退为模型默认思考强度",
                                model,
                                body.get("reasoning_effort"),
                            )
                            body.pop("reasoning_effort", None)
                            continue
                        raise DomainError(_extract_http_error(resp.status_code, raw_err, api_key), 502)
                    if resp.status_code >= 300:
                        raw_err = (await resp.aread()).decode("utf-8", errors="replace")
                        raise DomainError(_extract_http_error(resp.status_code, raw_err, api_key), 502)

                    text_parts: list[str] = []
                    reasoning_parts: list[str] = []
                    reasoning_details: list[Any] = []
                    tool_acc: dict[int, dict[str, str]] = {}
                    usage: dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
                    finish_reason = "stop"
                    saw_reasoning = False

                    content_type = resp.headers.get("content-type", "").lower()
                    if "application/json" in content_type and "text/event-stream" not in content_type:
                        payload = json.loads((await resp.aread()).decode("utf-8", errors="replace"))
                        if isinstance(payload, dict) and payload.get("error"):
                            msg_err = _extract_stream_error(payload, api_key)
                            logger.warning("OpenAI JSON 响应返回错误 model=%s: %s", model, msg_err)
                            raise DomainError(msg_err, 502)
                        choice = (payload.get("choices") or [{}])[0]
                        msg = choice.get("message") or {}
                        r_text = msg.get("reasoning_content")
                        if not isinstance(r_text, str) or not r_text:
                            r_text = msg.get("reasoning")
                        if isinstance(r_text, str) and r_text:
                            reasoning_parts.append(r_text)
                            saw_reasoning = True
                        if isinstance(msg.get("reasoning_details"), list) and msg["reasoning_details"]:
                            reasoning_details.extend(msg["reasoning_details"])
                            saw_reasoning = True
                        content = msg.get("content") or ""
                        if content:
                            text_parts.append(content)
                            yield {"type": "text_delta", "text": content}
                        raw_calls = msg.get("tool_calls") or []
                        calls = [
                            {
                                "id": tc.get("id") or f"call_{idx}",
                                "name": (tc.get("function") or {}).get("name", ""),
                                "arguments": _parse_args((tc.get("function") or {}).get("arguments", "")),
                            }
                            for idx, tc in enumerate(raw_calls)
                        ]
                        u = payload.get("usage") or {}
                        usage = {
                            "prompt_tokens": int(u.get("prompt_tokens") or 0),
                            "completion_tokens": int(u.get("completion_tokens") or 0),
                            "total_tokens": int(u.get("total_tokens") or 0),
                        }
                        yield {
                            "type": "done",
                            "text": "".join(text_parts),
                            "tool_calls": calls,
                            "usage": usage,
                            "finish_reason": choice.get("finish_reason") or "stop",
                            "saw_reasoning": saw_reasoning,
                            "reasoning_content": "".join(reasoning_parts),
                            "reasoning_details": reasoning_details or None,
                            "thinking_blocks": [],
                        }
                        return

                    async for line in resp.aiter_lines():
                        if not line:
                            continue
                        stripped = line.strip()
                        if not stripped.startswith("data:"):
                            if stripped.startswith("{"):
                                try:
                                    raw_obj = json.loads(stripped)
                                except Exception:
                                    raw_obj = None
                                if isinstance(raw_obj, dict) and raw_obj.get("error"):
                                    msg_err = _extract_stream_error(raw_obj, api_key)
                                    logger.warning("OpenAI 流式原始错误体 model=%s: %s", model, msg_err)
                                    raise DomainError(msg_err, 502)
                            continue
                        data_str = stripped[5:].strip()
                        if not data_str or data_str == "[DONE]":
                            continue
                        try:
                            chunk = json.loads(data_str)
                        except Exception:
                            continue
                        if isinstance(chunk, dict) and chunk.get("error"):
                            msg_err = _extract_stream_error(chunk, api_key)
                            logger.warning("OpenAI SSE 流内错误 model=%s: %s", model, msg_err)
                            raise DomainError(msg_err, 502)
                        if isinstance(chunk.get("usage"), dict):
                            u = chunk["usage"]
                            usage["prompt_tokens"] = int(u.get("prompt_tokens") or usage["prompt_tokens"])
                            usage["completion_tokens"] = int(u.get("completion_tokens") or usage["completion_tokens"])
                            usage["total_tokens"] = int(
                                u.get("total_tokens") or (usage["prompt_tokens"] + usage["completion_tokens"])
                            )
                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        choice = choices[0]
                        if choice.get("finish_reason"):
                            finish_reason = choice["finish_reason"]
                        delta = choice.get("delta") or {}
                        r_piece = delta.get("reasoning_content")
                        if not isinstance(r_piece, str) or not r_piece:
                            r_piece = delta.get("reasoning")
                        if isinstance(r_piece, str) and r_piece:
                            reasoning_parts.append(r_piece)
                            saw_reasoning = True
                        if isinstance(delta.get("reasoning_details"), list) and delta["reasoning_details"]:
                            reasoning_details.extend(delta["reasoning_details"])
                            saw_reasoning = True
                        piece = delta.get("content")
                        if isinstance(piece, str) and piece:
                            text_parts.append(piece)
                            yield {"type": "text_delta", "text": piece}
                        for tc in delta.get("tool_calls") or []:
                            idx = int(tc.get("index", 0))
                            slot = tool_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                            if tc.get("id"):
                                slot["id"] = str(tc["id"])
                            fn = tc.get("function") or {}
                            if fn.get("name"):
                                slot["name"] += str(fn["name"])
                            if fn.get("arguments"):
                                slot["arguments"] += str(fn["arguments"])

                    calls = [
                        {
                            "id": slot["id"] or f"call_{idx}",
                            "name": slot["name"],
                            "arguments": _parse_args(slot["arguments"]),
                        }
                        for idx, slot in sorted(tool_acc.items())
                        if slot["name"]
                    ]
                    if not usage["total_tokens"] and (usage["prompt_tokens"] or usage["completion_tokens"]):
                        usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
                    yield {
                        "type": "done",
                        "text": "".join(text_parts),
                        "tool_calls": calls,
                        "usage": usage,
                        "finish_reason": finish_reason,
                        "saw_reasoning": saw_reasoning,
                        "reasoning_content": "".join(reasoning_parts),
                        "reasoning_details": reasoning_details or None,
                        "thinking_blocks": [],
                    }
                    return
            except httpx.HTTPError as exc:
                raise DomainError(f"模型流式连接中断：{agent_crypto.sanitize_error(str(exc), api_key)}", 502) from exc


_ANTHROPIC_THINKING_BUDGETS = {"low": 1024, "medium": 4096, "high": 8192}


async def _stream_anthropic(
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    use_proxy: bool,
    temperature: float,
    max_tokens: int,
    reasoning_effort: str = "",
) -> AsyncIterator[dict[str, Any]]:
    chat_url, _ = _anthropic_endpoints(base_url)
    anth_messages = _to_anthropic_messages(messages)
    if anth_messages and anth_messages[-1].get("content"):
        anth_messages[-1]["content"][-1]["cache_control"] = {"type": "ephemeral"}
    body: dict[str, Any] = {
        "model": model,
        "system": [{"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}],
        "messages": anth_messages,
        "stream": True,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if reasoning_effort in _ANTHROPIC_THINKING_BUDGETS:
        # Anthropic 启用思考时不支持自定义 temperature，优先使用 Adaptive Thinking + output_config.effort
        body.pop("temperature", None)
        body["thinking"] = {"type": "adaptive"}
        body["output_config"] = {"effort": reasoning_effort}
        body["max_tokens"] = max(max_tokens, 8192)
    if tools:
        anth_tools = _to_anthropic_tools(tools)
        if anth_tools:
            anth_tools[-1]["cache_control"] = {"type": "ephemeral"}
        body["tools"] = anth_tools

    headers = _headers("anthropic", api_key)
    headers["Accept"] = "text/event-stream"

    try:
        async with _http_client(use_proxy) as client:
            for _attempt in range(3):
                async with client.stream("POST", chat_url, headers=headers, json=body) as resp:
                    if resp.status_code == 400:
                        raw_err = (await resp.aread()).decode("utf-8", errors="replace")
                        err_l = raw_err.lower()
                        if "output_config" in body and any(
                            k in err_l for k in ("output_config", "adaptive", "effort", "thinking", "extra", "unknown", "invalid")
                        ):
                            budget = _ANTHROPIC_THINKING_BUDGETS[reasoning_effort]
                            body.pop("output_config", None)
                            body["thinking"] = {"type": "enabled", "budget_tokens": budget}
                            body["max_tokens"] = max(max_tokens, budget + 2048)
                            continue
                        if "thinking" in body and any(
                            k in err_l for k in ("thinking", "budget_tokens", "unsupported", "not supported", "invalid", "extra")
                        ):
                            logger.info(
                                "Anthropic 模型 %s 不支持 thinking 参数，自动回退为标准模式",
                                model,
                            )
                            body.pop("thinking", None)
                            body.pop("output_config", None)
                            body["temperature"] = temperature
                            body["max_tokens"] = max_tokens
                            continue
                        raise DomainError(_extract_http_error(resp.status_code, raw_err, api_key), 502)
                    if resp.status_code >= 300:
                        raw_err = (await resp.aread()).decode("utf-8", errors="replace")
                        raise DomainError(_extract_http_error(resp.status_code, raw_err, api_key), 502)

                    text_parts: list[str] = []
                    blocks: dict[int, dict[str, Any]] = {}
                    usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
                    finish_reason = "stop"
                    saw_reasoning = False

                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if not data_str:
                            continue
                        try:
                            evt = json.loads(data_str)
                        except Exception:
                            continue
                        etype = evt.get("type")
                        if etype == "message_start":
                            u = (evt.get("message") or {}).get("usage") or {}
                            usage["prompt_tokens"] = (
                                int(u.get("input_tokens") or 0)
                                + int(u.get("cache_read_input_tokens") or 0)
                                + int(u.get("cache_creation_input_tokens") or 0)
                            )
                        elif etype == "content_block_start":
                            idx = int(evt.get("index", 0))
                            blk = evt.get("content_block") or {}
                            btype = blk.get("type")
                            if btype == "tool_use":
                                blocks[idx] = {
                                    "type": "tool_use",
                                    "id": blk.get("id") or f"toolu_{idx}",
                                    "name": blk.get("name") or "",
                                    "arguments": "",
                                }
                            elif btype == "thinking":
                                blocks[idx] = {
                                    "type": "thinking",
                                    "thinking": str(blk.get("thinking") or ""),
                                    "signature": str(blk.get("signature") or ""),
                                }
                                saw_reasoning = True
                            elif btype == "redacted_thinking":
                                blocks[idx] = {
                                    "type": "redacted_thinking",
                                    "data": str(blk.get("data") or ""),
                                }
                                saw_reasoning = True
                            else:
                                blocks[idx] = {"type": "text"}
                        elif etype == "content_block_delta":
                            idx = int(evt.get("index", 0))
                            delta = evt.get("delta") or {}
                            dtype = delta.get("type")
                            if dtype == "text_delta" and delta.get("text"):
                                piece = str(delta["text"])
                                text_parts.append(piece)
                                yield {"type": "text_delta", "text": piece}
                            elif dtype == "thinking_delta":
                                t_piece = str(delta.get("thinking") or "")
                                if idx in blocks and blocks[idx].get("type") == "thinking":
                                    blocks[idx]["thinking"] += t_piece
                                if t_piece:
                                    saw_reasoning = True
                            elif dtype == "signature_delta":
                                sig = str(delta.get("signature") or "")
                                if idx in blocks and blocks[idx].get("type") == "thinking":
                                    blocks[idx]["signature"] += sig
                            elif dtype == "input_json_delta" and idx in blocks:
                                blocks[idx]["arguments"] += str(delta.get("partial_json") or "")
                        elif etype == "message_delta":
                            delta = evt.get("delta") or {}
                            if delta.get("stop_reason"):
                                finish_reason = str(delta["stop_reason"])
                            u = evt.get("usage") or {}
                            if u.get("output_tokens"):
                                usage["completion_tokens"] = int(u["output_tokens"])
                        elif etype == "error":
                            err = evt.get("error") or {}
                            msg_err = agent_crypto.sanitize_error(err.get("message") or "Anthropic 流式返回错误", api_key)
                            logger.warning("Anthropic SSE 流内错误 model=%s: %s", model, msg_err)
                            raise DomainError(msg_err, 502)

                    calls = [
                        {
                            "id": blk["id"],
                            "name": blk["name"],
                            "arguments": _parse_args(blk["arguments"]),
                        }
                        for _, blk in sorted(blocks.items())
                        if blk.get("type") == "tool_use" and blk.get("name")
                    ]
                    thinking_blocks: list[dict[str, Any]] = []
                    reasoning_texts: list[str] = []
                    for _, blk in sorted(blocks.items()):
                        btype = blk.get("type")
                        if btype == "thinking":
                            tb: dict[str, Any] = {"type": "thinking", "thinking": blk.get("thinking") or ""}
                            if blk.get("signature"):
                                tb["signature"] = blk["signature"]
                            thinking_blocks.append(tb)
                            if tb["thinking"]:
                                reasoning_texts.append(tb["thinking"])
                        elif btype == "redacted_thinking":
                            thinking_blocks.append({"type": "redacted_thinking", "data": blk.get("data") or ""})

                    usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
                    yield {
                        "type": "done",
                        "text": "".join(text_parts),
                        "tool_calls": calls,
                        "usage": usage,
                        "finish_reason": finish_reason,
                        "saw_reasoning": saw_reasoning,
                        "reasoning_content": "".join(reasoning_texts),
                        "reasoning_details": None,
                        "thinking_blocks": thinking_blocks,
                    }
                    return
    except httpx.HTTPError as exc:
        raise DomainError(f"模型流式连接中断：{agent_crypto.sanitize_error(str(exc), api_key)}", 502) from exc


async def complete_text(
    *,
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    messages: list[dict[str, Any]],
    api_format: str = "auto",
    use_proxy: bool = False,
    temperature: float = 0.1,
    max_tokens: int = 2048,
    reasoning_effort: str = "",
) -> dict[str, Any]:
    final: dict[str, Any] = {"text": "", "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}
    async for event in stream_completion(
        base_url=base_url,
        api_key=api_key,
        model=model,
        system_prompt=system_prompt,
        messages=messages,
        tools=None,
        api_format=api_format,
        use_proxy=use_proxy,
        temperature=temperature,
        max_tokens=max_tokens,
        reasoning_effort=reasoning_effort,
    ):
        if event["type"] == "done":
            final = event
    return final
