"""Agent 凭据静态加密（AES-256-GCM）、SSRF 校验与错误信息脱敏。"""
from __future__ import annotations

import base64
import ipaddress
import os
from pathlib import Path
import secrets
import socket
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .models import DomainError

DEFAULT_PROXY_URL = "http://127.0.0.1:7897"
DEFAULT_EXA_MCP_URL = "https://mcp.exa.ai/mcp"
LOCAL_HOSTNAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}
BLOCKED_HOST_SUFFIXES = (".local", ".localhost", ".internal", ".home.arpa")
_VALID_API_FORMATS = {"auto", "openai", "anthropic"}
VALID_REASONING_EFFORTS = ("none", "low", "medium", "high")
_REASONING_EFFORT_ALIASES = {
    "off": "none",
    "disabled": "none",
    "disable": "none",
    "none": "none",
    "low": "low",
    "medium": "medium",
    "high": "high",
}


def normalize_reasoning_effort(raw: str | None) -> str:
    cleaned = str(raw or "").strip().lower()
    if not cleaned or cleaned in ("default", "auto"):
        return ""
    return _REASONING_EFFORT_ALIASES.get(cleaned, "")


def _candidate_env_files() -> list[Path]:
    explicit = os.environ.get("ENV_FILE")
    if explicit is not None:
        cleaned = explicit.strip()
        return [Path(cleaned).expanduser()] if cleaned else []
    candidates: list[Path] = []
    cwd_env = (Path.cwd() / ".env").resolve()
    candidates.append(cwd_env)
    try:
        repo_env = (Path(__file__).resolve().parents[3] / ".env").resolve()
        if repo_env not in candidates:
            candidates.append(repo_env)
    except IndexError:
        pass
    return candidates


def _parse_env_file(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    result: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        else:
            # 仅剥离未加引号值后的空白注释（保留 URL 或值内部紧贴的 #）
            for idx in range(1, len(val)):
                if val[idx] == "#" and val[idx - 1].isspace():
                    val = val[:idx].rstrip()
                    break
        result[key] = val
    return result


def _read_setting(name: str, env_map: dict[str, str] | None = None) -> str:
    direct = os.environ.get(name)
    if direct is not None and direct.strip() != "":
        return direct.strip()
    if env_map is None:
        env_map = _load_env_map()
    return (env_map.get(name) or "").strip()


def _load_env_map() -> dict[str, str]:
    merged: dict[str, str] = {}
    # 后备文件先载入，高优先级文件覆盖低优先级
    for candidate in reversed(_candidate_env_files()):
        merged.update(_parse_env_file(candidate))
    return merged


def _as_bool(raw: str) -> bool:
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _master_key_path(db_path: str) -> Path:
    explicit = os.environ.get("AGENT_KEY_PATH", "").strip()
    if explicit:
        return Path(explicit).expanduser().resolve()
    resolved = Path(db_path).resolve()
    if resolved.parent.name == "data" and (resolved.parent.parent / "runtime").is_dir():
        return resolved.parent.parent / "runtime" / ".agent_master.key"
    return resolved.parent / ".agent_master.key"


def _decode_key_bytes(raw: str) -> bytes:
    cleaned = raw.strip()
    if len(cleaned) == 64:
        try:
            key = bytes.fromhex(cleaned)
            if len(key) == 32:
                return key
        except ValueError:
            pass
    padded = cleaned + "=" * (-len(cleaned) % 4)
    try:
        key = base64.urlsafe_b64decode(padded.encode("ascii"))
    except Exception as exc:
        raise RuntimeError("AGENT_MASTER_KEY 须为 32 字节 base64url 或 64 位十六进制密钥") from exc
    if len(key) != 32:
        raise RuntimeError("AGENT_MASTER_KEY 长度必须为 32 字节")
    return key


def load_master_key(db_path: str) -> bytes:
    env_key = os.environ.get("AGENT_MASTER_KEY", "").strip()
    if env_key:
        return _decode_key_bytes(env_key)
    path = _master_key_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        return _decode_key_bytes(path.read_text(encoding="utf-8"))
    generated = secrets.token_bytes(32)
    encoded = base64.urlsafe_b64encode(generated).decode("ascii") + "\n"
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return _decode_key_bytes(path.read_text(encoding="utf-8"))
    try:
        os.write(fd, encoded.encode("ascii"))
    finally:
        os.close(fd)
    return generated


def encrypt_secret(db_path: str, user_id: str, secret: str) -> tuple[bytes, bytes]:
    key = load_master_key(db_path)
    nonce = secrets.token_bytes(12)
    aad = f"fm-agent-key-v1:{user_id}".encode("utf-8")
    ciphertext = AESGCM(key).encrypt(nonce, secret.encode("utf-8"), aad)
    return nonce, ciphertext


def decrypt_secret(db_path: str, user_id: str, nonce: bytes | None, ciphertext: bytes | None) -> str:
    if not nonce or not ciphertext:
        raise DomainError("尚未配置 LLM API Key，请先在设置中填写", 400)
    key = load_master_key(db_path)
    aad = f"fm-agent-key-v1:{user_id}".encode("utf-8")
    try:
        return AESGCM(key).decrypt(bytes(nonce), bytes(ciphertext), aad).decode("utf-8")
    except (InvalidTag, ValueError) as exc:
        raise DomainError("已保存的 API Key 无法解密（主密钥已更换或数据库已恢复），请重新填写 API Key", 409) from exc


def mask_key(secret: str) -> str:
    cleaned = secret.strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 4:
        return "••••"
    if len(cleaned) <= 8:
        return "••••" + cleaned[-2:]
    return f"{cleaned[:3]}••••{cleaned[-4:]}"


def _is_loopback_host(host: str) -> bool:
    low = host.lower().strip("[]")
    if low in LOCAL_HOSTNAMES:
        return True
    try:
        return ipaddress.ip_address(low).is_loopback
    except ValueError:
        return False


def _ip_is_blocked(raw_ip: str) -> bool:
    addr = ipaddress.ip_address(raw_ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def allow_local_llm() -> bool:
    return _as_bool(_read_setting("ALLOW_LOCAL_LLM"))


def resolve_proxy_url(use_proxy: bool) -> str | None:
    if not use_proxy:
        return None
    env_map = _load_env_map()
    for env_name in ("AGENT_PROXY_URL", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        value = _read_setting(env_name, env_map)
        if value:
            return value
    return DEFAULT_PROXY_URL


def load_server_llm_defaults() -> dict[str, object]:
    """从进程环境变量或本地 .env 读取服务器默认 LLM 配置（绝不向前端暴露明文密钥）。"""
    env_map = _load_env_map()
    raw_url = _read_setting("LLM_BASE_URL", env_map)
    api_key = _read_setting("LLM_API_KEY", env_map)
    model = _read_setting("LLM_MODEL", env_map)
    shortcut_model = _read_setting("SHORTCUT_LLM_MODEL", env_map)
    reasoning_effort = normalize_reasoning_effort(_read_setting("LLM_REASONING_EFFORT", env_map))
    raw_fmt = _read_setting("LLM_API_FORMAT", env_map).lower()
    api_format = raw_fmt if raw_fmt in _VALID_API_FORMATS else "auto"
    use_proxy = _as_bool(_read_setting("LLM_USE_PROXY", env_map))

    normalized_url = ""
    url_error = ""
    if raw_url:
        try:
            normalized_url, _ = validate_provider_url(raw_url, use_proxy=use_proxy, resolve_dns=False)
        except DomainError as exc:
            url_error = exc.message

    available = bool(normalized_url and api_key and not url_error)
    return {
        "available": available,
        "base_url": normalized_url,
        "api_key": api_key,
        "has_key": bool(api_key),
        "key_hint": mask_key(api_key) if api_key else "",
        "model": model,
        "shortcut_model": shortcut_model,
        "reasoning_effort": reasoning_effort,
        "api_format": api_format,
        "use_proxy": use_proxy,
        "error": url_error,
    }


def load_web_search_settings() -> dict[str, object]:
    """从进程环境变量或本地 .env 读取联网搜索配置（默认启用 Exa 免 Key MCP）。"""
    env_map = _load_env_map()
    raw_enabled = _read_setting("WEB_SEARCH_ENABLED", env_map)
    enabled = True if raw_enabled == "" else _as_bool(raw_enabled)

    api_key = _read_setting("EXA_API_KEY", env_map)
    raw_url = _read_setting("WEB_SEARCH_MCP_URL", env_map) or DEFAULT_EXA_MCP_URL

    raw_proxy = _read_setting("WEB_SEARCH_USE_PROXY", env_map).lower()
    if raw_proxy in ("1", "true", "yes", "on", "proxy"):
        proxy_mode = "proxy"
    elif raw_proxy in ("0", "false", "no", "off", "direct"):
        proxy_mode = "direct"
    else:
        proxy_mode = "auto"

    explicit_proxy = ""
    for env_name in ("AGENT_PROXY_URL", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        val = _read_setting(env_name, env_map)
        if val:
            explicit_proxy = val
            break
    llm_use_proxy = _as_bool(_read_setting("LLM_USE_PROXY", env_map))
    prefer_proxy = bool(explicit_proxy or llm_use_proxy)
    proxy_url = explicit_proxy or DEFAULT_PROXY_URL

    normalized_url = DEFAULT_EXA_MCP_URL
    url_error = ""
    try:
        normalized_url, _ = validate_provider_url(
            raw_url,
            use_proxy=(proxy_mode != "direct"),
            resolve_dns=False,
        )
    except DomainError as exc:
        normalized_url = ""
        url_error = exc.message

    return {
        "enabled": bool(enabled and not url_error),
        "configured_enabled": enabled,
        "provider": "Exa MCP",
        "mcp_url": normalized_url,
        "api_key": api_key,
        "has_key": bool(api_key),
        "key_hint": mask_key(api_key) if api_key else "",
        "proxy_mode": proxy_mode,
        "prefer_proxy": prefer_proxy,
        "proxy_url": proxy_url,
        "error": url_error,
    }


def validate_public_web_url(url: str) -> str:
    """校验可供联网抓取工具访问的公开网页 URL，严格拦截本机、内网与云元数据地址。"""
    raw = (url or "").strip()
    if not raw or len(raw) > 2048:
        raise DomainError("网页 URL 不能为空且长度不可超过 2048 字符")
    parsed = urlsplit(raw)
    scheme = parsed.scheme.lower()
    if scheme not in ("https", "http"):
        raise DomainError("网页 URL 仅支持 http:// 或 https:// 协议")
    if not parsed.hostname or parsed.username or parsed.password:
        raise DomainError("网页 URL 格式无效，不可包含凭据")
    host = parsed.hostname.lower().strip("[]")
    if host in LOCAL_HOSTNAMES or host.endswith(BLOCKED_HOST_SUFFIXES):
        raise DomainError("不允许抓取本机或内网域名")
    try:
        if _ip_is_blocked(host):
            raise DomainError("不允许抓取内网、回环或云元数据 IP 地址")
    except ValueError:
        pass
    port = parsed.port
    default_port = 443 if scheme == "https" else 80
    host_display = f"[{host}]" if ":" in host else host
    authority = host_display + (f":{port}" if port and port != default_port else "")
    path = parsed.path or ""
    query = f"?{parsed.query}" if parsed.query else ""
    return f"{scheme}://{authority}{path}{query}"


def origin_of_url(url: str) -> str:
    parsed = urlsplit(url.strip())
    if not parsed.scheme or not parsed.hostname:
        return ""
    scheme = parsed.scheme.lower()
    host = parsed.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    port = parsed.port or (443 if scheme == "https" else 80)
    return f"{scheme}://{host}:{port}"


def validate_provider_url(url: str, *, use_proxy: bool = False, resolve_dns: bool = True) -> tuple[str, str]:
    raw = (url or "").strip()
    if not raw:
        raise DomainError("请填写 LLM 接口地址（Base URL）")
    parsed = urlsplit(raw)
    scheme = parsed.scheme.lower()
    if scheme not in ("https", "http"):
        raise DomainError("接口地址必须以 https:// 开头")
    if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise DomainError("接口地址格式无效，不可包含凭据、查询参数或片段")
    host = parsed.hostname.lower()
    local_ok = allow_local_llm() and _is_loopback_host(host)
    if scheme == "http" and not local_ok:
        raise DomainError("出于安全要求，远程 LLM 接口必须使用 https://（本机模型需服务端开启 ALLOW_LOCAL_LLM=1）")
    if not local_ok:
        if host in LOCAL_HOSTNAMES or host.endswith(BLOCKED_HOST_SUFFIXES):
            raise DomainError("不允许访问本机或内网域名作为 LLM 接口地址")
        try:
            if _ip_is_blocked(host):
                raise DomainError("不允许访问内网、回环或云元数据 IP 地址")
        except ValueError:
            pass
        if resolve_dns and not use_proxy:
            port = parsed.port or (443 if scheme == "https" else 80)
            try:
                infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            except socket.gaierror as exc:
                raise DomainError(f"无法解析接口域名 {host}，若访问海外服务请开启系统代理") from exc
            for info in infos:
                ip = info[4][0]
                if _ip_is_blocked(ip):
                    raise DomainError("接口域名解析到了受限的内网或回环地址，已拦截")
    clean_path = parsed.path.rstrip("/")
    port = parsed.port
    default_port = 443 if scheme == "https" else 80
    host_display = f"[{host}]" if ":" in host else host
    authority = host_display + (f":{port}" if port and port != default_port else "")
    normalized = f"{scheme}://{authority}{clean_path}"
    return normalized, origin_of_url(normalized)


def sanitize_error(message: str, secret: str | None = None) -> str:
    text = str(message or "").strip()
    if secret and len(secret) >= 4:
        text = text.replace(secret, "[REDACTED]")
    if len(text) > 400:
        text = text[:400] + "…"
    return text or "上游模型服务请求失败"
