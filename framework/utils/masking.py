import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

MASK_PLACEHOLDER = "***REDACTED***"

_SAFE_KEYS: frozenset[str] = frozenset({"token_type"})

_SENSITIVE_KEY_TOKENS: tuple[str, ...] = (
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

_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\b")
_BEARER_RE = re.compile(r"(?i)(\bBearer\s+)([^\s\"'&,;]+)")
_BASIC_AUTH_RE = re.compile(r"(?i)(\bBasic\s+)([A-Za-z0-9+/=]{4,})")
_URL_USERINFO_RE = re.compile(r"(://[^:/\s]+:)([^@/\s]+)(@)")
_QUERY_SECRET_RE = re.compile(
    r"(?i)([?&](?:token|access_token|refresh_token|password|secret|api_key|apikey)=)([^&\s#'\"]+)"
)
_INLINE_KV_RE = re.compile(
    r"(?i)([\"']?(?:password|passwd|access_token|refresh_token|token|secret|api_key|cookie|set-cookie|authorization)[\"']?\s*[:=]\s*[\"'])([^\"']+)([\"'])"
)


def is_sensitive_key(key: str) -> bool:
    normalized = key.strip().lower().replace("-", "_")
    if normalized in _SAFE_KEYS:
        return False
    return any(token in normalized for token in _SENSITIVE_KEY_TOKENS)


def mask_string(value: str, extra_secrets: Iterable[str] = ()) -> str:
    if not value:
        return value

    masked = _JWT_RE.sub(MASK_PLACEHOLDER, value)
    masked = _BEARER_RE.sub(rf"\1{MASK_PLACEHOLDER}", masked)
    masked = _BASIC_AUTH_RE.sub(rf"\1{MASK_PLACEHOLDER}", masked)
    masked = _URL_USERINFO_RE.sub(rf"\1{MASK_PLACEHOLDER}\3", masked)
    masked = _QUERY_SECRET_RE.sub(rf"\1{MASK_PLACEHOLDER}", masked)
    masked = _INLINE_KV_RE.sub(rf"\1{MASK_PLACEHOLDER}\3", masked)

    for secret in extra_secrets:
        if secret and len(secret) >= 4 and secret in masked:
            masked = masked.replace(secret, MASK_PLACEHOLDER)

    return masked


def mask_url(url: str, extra_secrets: Iterable[str] = ()) -> str:
    return mask_string(url, extra_secrets=extra_secrets)


def mask_headers(
    headers: Mapping[str, str],
    extra_secrets: Iterable[str] = (),
) -> dict[str, str]:
    sanitized: dict[str, str] = {}
    for key, value in headers.items():
        if is_sensitive_key(key):
            sanitized[key] = MASK_PLACEHOLDER
        else:
            sanitized[key] = mask_string(str(value), extra_secrets=extra_secrets)
    return sanitized


def mask_data(data: Any, extra_secrets: Iterable[str] = ()) -> Any:
    if isinstance(data, Mapping):
        result: dict[str, Any] = {}
        for raw_key, val in data.items():
            key_str = str(raw_key)
            if isinstance(val, (Mapping, list, tuple)):
                result[key_str] = mask_data(val, extra_secrets=extra_secrets)
            elif is_sensitive_key(key_str):
                result[key_str] = MASK_PLACEHOLDER
            else:
                result[key_str] = mask_data(val, extra_secrets=extra_secrets)
        return result

    if isinstance(data, list):
        return [mask_data(item, extra_secrets=extra_secrets) for item in data]

    if isinstance(data, tuple):
        return tuple(mask_data(item, extra_secrets=extra_secrets) for item in data)

    if isinstance(data, str):
        return mask_string(data, extra_secrets=extra_secrets)

    return data


def mask_json_text(raw_text: str, extra_secrets: Iterable[str] = ()) -> str:
    if not raw_text:
        return raw_text
    try:
        parsed = json.loads(raw_text)
    except (json.JSONDecodeError, TypeError):
        return mask_string(raw_text, extra_secrets=extra_secrets)

    masked = mask_data(parsed, extra_secrets=extra_secrets)
    return json.dumps(masked, ensure_ascii=False, indent=2)
