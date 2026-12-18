import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

import httpx

MASK_PLACEHOLDER = "***REDACTED***"

_SAFE_KEYS = frozenset({"token_type"})
_SENSITIVE_KEY_TOKENS = (
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "authorization",
    "cookie",
    "set_cookie",
    "api_key",
    "apikey",
    "private_key",
    "jwt",
)

# Negative lookbehind/lookahead avoids \b failing when a base64url JWT ends with '-'.
_JWT_RE = re.compile(
    r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}(?![A-Za-z0-9_-])"
)
_BEARER_RE = re.compile(r"(?i)(\bBearer\s+)([^\s\"'&,;]+)")
_BASIC_AUTH_RE = re.compile(r"(?i)(\bBasic\s+)([A-Za-z0-9+/=]{4,})")
_URL_USERINFO_RE = re.compile(r"(://[^:/\s]+:)([^@/\s]+)(@)")
_QUERY_SECRET_RE = re.compile(
    r"(?i)([?&](?:token|access_token|refresh_token|password|secret|api_key|apikey)=)([^&\s#'\"]+)"
)
_INLINE_QUOTED_KV_RE = re.compile(
    r"(?i)([\"']?(?:password|passwd|access_token|refresh_token|token|secret|api_key|cookie|set-cookie|authorization)[\"']?\s*[:=]\s*[\"'])([^\"']+)([\"'])"
)
_INLINE_UNQUOTED_KV_RE = re.compile(
    r"(?i)(\b(?:password|passwd|access_token|refresh_token|token|secret|api_key)=)([^\s\"'&,;]+)"
)


def is_sensitive_key(key: str) -> bool:
    normalized = key.strip().lower().replace("-", "_")
    return normalized not in _SAFE_KEYS and any(t in normalized for t in _SENSITIVE_KEY_TOKENS)


def mask_string(value: str, extra_secrets: Iterable[str] = ()) -> str:
    if not value:
        return value

    masked = _JWT_RE.sub(MASK_PLACEHOLDER, value)
    masked = _BEARER_RE.sub(rf"\1{MASK_PLACEHOLDER}", masked)
    masked = _BASIC_AUTH_RE.sub(rf"\1{MASK_PLACEHOLDER}", masked)
    masked = _URL_USERINFO_RE.sub(rf"\1{MASK_PLACEHOLDER}\3", masked)
    masked = _QUERY_SECRET_RE.sub(rf"\1{MASK_PLACEHOLDER}", masked)
    masked = _INLINE_QUOTED_KV_RE.sub(rf"\1{MASK_PLACEHOLDER}\3", masked)
    masked = _INLINE_UNQUOTED_KV_RE.sub(rf"\1{MASK_PLACEHOLDER}", masked)

    for secret in extra_secrets:
        if secret and len(secret) >= 4 and secret in masked:
            masked = masked.replace(secret, MASK_PLACEHOLDER)
    return masked


def mask_url(url: str, extra_secrets: Iterable[str] = ()) -> str:
    return mask_string(url, extra_secrets=extra_secrets)


def mask_headers(headers: Mapping[str, str], extra_secrets: Iterable[str] = ()) -> dict[str, str]:
    return {
        k: MASK_PLACEHOLDER if is_sensitive_key(k) else mask_string(str(v), extra_secrets)
        for k, v in headers.items()
    }


def _mask_seq(items: Iterable[Any], extra_secrets: Iterable[str], *, sensitive: bool) -> list[Any]:
    out: list[Any] = []
    for item in items:
        if isinstance(item, Mapping):
            out.append(mask_data(item, extra_secrets))
        elif isinstance(item, (list, tuple)):
            seq = _mask_seq(item, extra_secrets, sensitive=sensitive)
            out.append(tuple(seq) if isinstance(item, tuple) else seq)
        else:
            out.append(MASK_PLACEHOLDER if sensitive else mask_data(item, extra_secrets))
    return out


def mask_data(data: Any, extra_secrets: Iterable[str] = ()) -> Any:
    if isinstance(data, Mapping):
        result: dict[str, Any] = {}
        for raw_key, val in data.items():
            key = str(raw_key)
            sensitive = is_sensitive_key(key)
            if isinstance(val, Mapping):
                result[key] = mask_data(val, extra_secrets)
            elif isinstance(val, (list, tuple)):
                seq = _mask_seq(val, extra_secrets, sensitive=sensitive)
                result[key] = tuple(seq) if isinstance(val, tuple) else seq
            else:
                result[key] = MASK_PLACEHOLDER if sensitive else mask_data(val, extra_secrets)
        return result
    if isinstance(data, list):
        return [mask_data(item, extra_secrets) for item in data]
    if isinstance(data, tuple):
        return tuple(mask_data(item, extra_secrets) for item in data)
    if isinstance(data, str):
        return mask_string(data, extra_secrets)
    return data


def mask_json_text(raw_text: str, extra_secrets: Iterable[str] = ()) -> str:
    if not raw_text:
        return raw_text
    try:
        parsed = json.loads(raw_text)
    except (json.JSONDecodeError, TypeError):
        return mask_string(raw_text, extra_secrets)
    return json.dumps(mask_data(parsed, extra_secrets), ensure_ascii=False, indent=2)


def _sh_quote(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


def build_masked_curl(request: httpx.Request, extra_secrets: Iterable[str] = ()) -> str:
    parts = [
        "curl",
        "-X",
        request.method.upper(),
        _sh_quote(mask_url(str(request.url), extra_secrets)),
    ]
    for key, val in mask_headers(dict(request.headers), extra_secrets).items():
        if key.lower() not in {"content-length", "host"}:
            parts.extend(["-H", _sh_quote(f"{key}: {val}")])
    if request.content:
        body = mask_json_text(request.content.decode("utf-8", errors="replace"), extra_secrets)
        parts.extend(["-d", _sh_quote(" ".join(line.strip() for line in body.splitlines()))])
    return " ".join(parts)
