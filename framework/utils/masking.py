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

# Use negative lookbehind/lookahead for Base64URL alphabet instead of \b so tokens ending
# with '-' or '_' followed by whitespace/quotes are always matched.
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
    masked = _INLINE_QUOTED_KV_RE.sub(rf"\1{MASK_PLACEHOLDER}\3", masked)
    masked = _INLINE_UNQUOTED_KV_RE.sub(rf"\1{MASK_PLACEHOLDER}", masked)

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


def _mask_sequence_under_sensitive_key(
    items: Iterable[Any],
    extra_secrets: Iterable[str],
) -> list[Any]:
    sanitized_items: list[Any] = []
    for item in items:
        if isinstance(item, Mapping):
            sanitized_items.append(mask_data(item, extra_secrets=extra_secrets))
        elif isinstance(item, list):
            sanitized_items.append(_mask_sequence_under_sensitive_key(item, extra_secrets))
        elif isinstance(item, tuple):
            sanitized_items.append(tuple(_mask_sequence_under_sensitive_key(item, extra_secrets)))
        else:
            sanitized_items.append(MASK_PLACEHOLDER)
    return sanitized_items


def mask_data(data: Any, extra_secrets: Iterable[str] = ()) -> Any:
    if isinstance(data, Mapping):
        result: dict[str, Any] = {}
        for raw_key, val in data.items():
            key_str = str(raw_key)
            sensitive = is_sensitive_key(key_str)
            if isinstance(val, Mapping):
                result[key_str] = mask_data(val, extra_secrets=extra_secrets)
            elif isinstance(val, list):
                if sensitive:
                    result[key_str] = _mask_sequence_under_sensitive_key(val, extra_secrets)
                else:
                    result[key_str] = [mask_data(v, extra_secrets=extra_secrets) for v in val]
            elif isinstance(val, tuple):
                if sensitive:
                    result[key_str] = tuple(_mask_sequence_under_sensitive_key(val, extra_secrets))
                else:
                    result[key_str] = tuple(mask_data(v, extra_secrets=extra_secrets) for v in val)
            elif sensitive:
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
