from collections.abc import Iterable

import httpx

from framework.utils.masking import mask_headers, mask_json_text, mask_url


def _shell_single_quote(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


def build_masked_curl(request: httpx.Request, extra_secrets: Iterable[str] = ()) -> str:
    parts: list[str] = [
        "curl",
        "-X",
        request.method.upper(),
        _shell_single_quote(mask_url(str(request.url), extra_secrets=extra_secrets)),
    ]

    sanitized_headers = mask_headers(dict(request.headers), extra_secrets=extra_secrets)
    for key, value in sanitized_headers.items():
        if key.lower() in {"content-length", "host"}:
            continue
        parts.extend(["-H", _shell_single_quote(f"{key}: {value}")])

    body_bytes = request.content
    if body_bytes:
        raw_body = body_bytes.decode("utf-8", errors="replace")
        masked_body = mask_json_text(raw_body, extra_secrets=extra_secrets)
        compact_body = " ".join(line.strip() for line in masked_body.splitlines())
        parts.extend(["-d", _shell_single_quote(compact_body)])

    return " ".join(parts)
