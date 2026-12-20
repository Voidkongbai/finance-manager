"""Agent 联网搜索与网页抓取客户端（基于 Exa 托管 MCP Streamable HTTP，免 Key 可用）。"""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import quote

import httpx

from . import agent_crypto
from .models import DomainError

WEB_TIMEOUT = httpx.Timeout(connect=12.0, read=25.0, write=12.0, pool=12.0)
MAX_SEARCH_CHARS = 12_000
MAX_FETCH_CHARS = 15_000
MAX_FETCH_URLS = 3


def _build_endpoint(mcp_url: str, api_key: str) -> str:
    if not api_key:
        return mcp_url
    sep = "&" if "?" in mcp_url else "?"
    return f"{mcp_url}{sep}exaApiKey={quote(api_key, safe='')}"


def _proxy_candidates(cfg: dict[str, Any]) -> list[str | None]:
    mode = str(cfg.get("proxy_mode") or "auto")
    proxy_url = str(cfg.get("proxy_url") or agent_crypto.DEFAULT_PROXY_URL)
    if mode == "proxy":
        return [proxy_url]
    if mode == "direct":
        return [None]
    # auto：按环境倾向优先尝试，遇到连接/代理错误自动回退另一路线
    if cfg.get("prefer_proxy"):
        return [proxy_url, None]
    return [None, proxy_url]


def _parse_mcp_body(response: httpx.Response) -> dict[str, Any]:
    content_type = (response.headers.get("content-type") or "").lower()
    raw_text = response.text or ""
    if "text/event-stream" in content_type or raw_text.lstrip().startswith("event:"):
        last_payload: dict[str, Any] | None = None
        data_lines: list[str] = []
        for line in raw_text.splitlines():
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
            elif not line.strip() and data_lines:
                chunk = "\n".join(data_lines).strip()
                data_lines = []
                if chunk:
                    try:
                        parsed = json.loads(chunk)
                        if isinstance(parsed, dict) and ("result" in parsed or "error" in parsed):
                            last_payload = parsed
                    except json.JSONDecodeError:
                        continue
        if data_lines:
            chunk = "\n".join(data_lines).strip()
            if chunk:
                try:
                    parsed = json.loads(chunk)
                    if isinstance(parsed, dict) and ("result" in parsed or "error" in parsed):
                        last_payload = parsed
                except json.JSONDecodeError:
                    pass
        if last_payload is None:
            raise DomainError("联网搜索服务返回了无法解析的流式响应", 502)
        return last_payload

    try:
        parsed = response.json()
    except Exception as exc:
        raise DomainError("联网搜索服务返回了非 JSON 响应", 502) from exc
    if not isinstance(parsed, dict):
        raise DomainError("联网搜索服务响应格式异常", 502)
    return parsed


def _extract_mcp_text(payload: dict[str, Any], api_key: str) -> str:
    if isinstance(payload.get("error"), dict):
        err = payload["error"]
        msg = agent_crypto.sanitize_error(str(err.get("message") or err), api_key)
        raise DomainError(f"联网搜索服务返回错误：{msg}", 502)
    result = payload.get("result")
    if not isinstance(result, dict):
        raise DomainError("联网搜索服务缺少 result 字段", 502)
    blocks = result.get("content") or []
    texts: list[str] = []
    if isinstance(blocks, list):
        for blk in blocks:
            if isinstance(blk, dict) and blk.get("type") == "text" and isinstance(blk.get("text"), str):
                texts.append(blk["text"])
    joined = "\n\n".join(t for t in texts if t.strip()).strip()
    if result.get("isError"):
        msg = agent_crypto.sanitize_error(joined or "未知错误", api_key)
        low = msg.lower()
        if "rate limit" in low or "quota" in low or "429" in low:
            raise DomainError(
                "Exa 免费联网搜索触发频率限制，请稍后重试，或在本地 .env 中配置可选的 EXA_API_KEY 以提升额度。",
                429,
            )
        raise DomainError(f"联网搜索调用失败：{msg}", 502)
    return joined


def _call_exa_tool(tool_name: str, arguments: dict[str, Any]) -> str:
    cfg = agent_crypto.load_web_search_settings()
    if cfg["error"]:
        raise DomainError(f".env 中的 WEB_SEARCH_MCP_URL 配置无效：{cfg['error']}", 400)
    if not cfg["enabled"]:
        raise DomainError("联网搜索功能已在本地 .env 中关闭（WEB_SEARCH_ENABLED=0）", 400)

    api_key = str(cfg["api_key"] or "")
    endpoint = _build_endpoint(str(cfg["mcp_url"]), api_key)
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": tool_name,
            "arguments": arguments,
        },
    }
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }

    candidates = _proxy_candidates(cfg)
    last_exc: Exception | None = None
    response: httpx.Response | None = None
    for idx, proxy in enumerate(candidates):
        try:
            with httpx.Client(
                timeout=WEB_TIMEOUT,
                proxy=proxy,
                trust_env=False,
                follow_redirects=False,
            ) as client:
                response = client.post(endpoint, headers=headers, json=body)
            break
        except (httpx.ProxyError, httpx.ConnectError, httpx.ConnectTimeout) as exc:
            last_exc = exc
            if idx + 1 < len(candidates):
                continue
            msg = agent_crypto.sanitize_error(str(exc), api_key)
            raise DomainError(f"无法连接联网搜索服务，请检查网络或代理设置：{msg}", 502) from exc
        except httpx.TimeoutException as exc:
            msg = agent_crypto.sanitize_error(str(exc), api_key)
            raise DomainError(f"联网搜索请求超时，请稍后重试：{msg}", 504) from exc
        except httpx.HTTPError as exc:
            msg = agent_crypto.sanitize_error(str(exc), api_key)
            raise DomainError(f"联网搜索网络请求失败：{msg}", 502) from exc

    if response is None:
        msg = agent_crypto.sanitize_error(str(last_exc or "连接失败"), api_key)
        raise DomainError(f"无法连接联网搜索服务：{msg}", 502)

    if response.status_code == 429:
        raise DomainError(
            "Exa 免费联网搜索触发频率限制（HTTP 429），请稍后重试，或在 .env 中配置可选的 EXA_API_KEY。",
            429,
        )
    if response.status_code >= 400:
        detail = agent_crypto.sanitize_error(response.text[:300], api_key)
        raise DomainError(f"联网搜索服务返回 HTTP {response.status_code}：{detail}", 502)

    payload = _parse_mcp_body(response)
    return _extract_mcp_text(payload, api_key)


def _extract_sources(text: str) -> list[dict[str, str]]:
    """从 Exa 返回的标准文本块中提取 Title / URL / Published 便于引用。"""
    sources: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    current: dict[str, str] = {}

    def _flush():
        url = current.get("url", "").strip()
        if url and url not in seen_urls:
            seen_urls.add(url)
            sources.append({
                "title": current.get("title", "").strip() or url,
                "url": url,
                "published": current.get("published", "").strip(),
            })

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line.startswith("Title:"):
            if current.get("url"):
                _flush()
            current = {"title": line[6:].strip()}
        elif line.startswith("URL:"):
            current["url"] = line[4:].strip()
        elif line.startswith("Published:"):
            pub = line[10:].strip()
            if pub and pub.upper() != "N/A":
                current["published"] = pub
    if current.get("url"):
        _flush()
    return sources


def _clip_text(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit].rstrip() + "\n\n…（内容较长已自动截断，如需细看特定页面请使用 web_fetch）", True


def search_web(
    *,
    query: str,
    objective: str = "",
    num_results: int = 5,
) -> dict[str, Any]:
    cleaned_query = re.sub(r"\s+", " ", str(query or "")).strip()
    if not cleaned_query:
        raise DomainError("请输入要搜索的关键词或商品描述")
    if len(cleaned_query) > 400:
        cleaned_query = cleaned_query[:400]

    cleaned_objective = re.sub(r"\s+", " ", str(objective or "")).strip()
    if not cleaned_objective:
        cleaned_objective = (
            f"查找与「{cleaned_query}」最相关的最新参考价格、促销好价、规格参数与真实口碑评测，"
            "优先展示消费攻略、什么值得买、官方信息及权威评测。"
        )
    if len(cleaned_objective) > 1000:
        cleaned_objective = cleaned_objective[:1000]

    try:
        limit = int(num_results)
    except (TypeError, ValueError):
        limit = 5
    limit = max(1, min(8, limit))

    raw_text = _call_exa_tool(
        "web_search_exa",
        {
            "query": cleaned_query,
            "objective": cleaned_objective,
            "numResults": limit,
        },
    )
    sources = _extract_sources(raw_text)
    clipped, truncated = _clip_text(raw_text, MAX_SEARCH_CHARS)
    return {
        "provider": "Exa MCP",
        "query": cleaned_query,
        "result_count": len(sources),
        "sources": sources[:limit],
        "content": clipped or "未搜索到相关公开网页内容。",
        "truncated": truncated,
    }


def fetch_webpage(
    *,
    urls: list[str],
    max_characters: int = 8000,
    offset: int = 0,
) -> dict[str, Any]:
    if not isinstance(urls, list) or not urls:
        raise DomainError("请提供至少一个需要读取的网页 URL")
    if len(urls) > MAX_FETCH_URLS:
        raise DomainError(f"单次最多读取 {MAX_FETCH_URLS} 个网页链接")

    safe_urls: list[str] = []
    for raw_url in urls:
        safe = agent_crypto.validate_public_web_url(str(raw_url or ""))
        if safe not in safe_urls:
            safe_urls.append(safe)

    try:
        max_chars = int(max_characters)
    except (TypeError, ValueError):
        max_chars = 8000
    max_chars = max(500, min(15_000, max_chars))

    try:
        start_offset = int(offset)
    except (TypeError, ValueError):
        start_offset = 0
    start_offset = max(0, start_offset)

    args: dict[str, Any] = {
        "urls": safe_urls,
        "maxCharacters": max_chars,
    }
    if start_offset > 0:
        args["offset"] = start_offset

    raw_text = _call_exa_tool("web_fetch_exa", args)
    clipped, truncated = _clip_text(raw_text, MAX_FETCH_CHARS)
    return {
        "provider": "Exa MCP",
        "urls": safe_urls,
        "offset": start_offset,
        "content": clipped or "目标网页未返回可提取的正文内容。",
        "truncated": truncated,
    }
