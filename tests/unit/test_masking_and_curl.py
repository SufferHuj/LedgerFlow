import httpx
import pytest

from framework.utils.curl import build_masked_curl
from framework.utils.masking import (
    MASK_PLACEHOLDER,
    mask_data,
    mask_headers,
    mask_json_text,
    mask_string,
    mask_url,
)

FAKE_JWT = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJzdWIiOiIxMjM0NTY3ODkwIiwicm9sZSI6IlVTRVIifQ."
    "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
)


@pytest.mark.unit
def test_mask_data_recursively_redacts_secrets_and_preserves_safe_fields() -> None:
    payload = {
        "email": "alice@ledgerflow.test",
        "password": "SuperSecretPassword!42",
        "tokens": {
            "access_token": FAKE_JWT,
            "refresh_token": "refresh-raw-secret-value",
            "token_type": "bearer",
        },
        "nested_list": [
            {"api_key": "sk_live_99999", "amount": "250.00"},
            f"Authorization: Bearer {FAKE_JWT}",
        ],
    }

    sanitized = mask_data(payload)

    assert sanitized["email"] == "alice@ledgerflow.test"
    assert sanitized["password"] == MASK_PLACEHOLDER
    assert sanitized["tokens"]["access_token"] == MASK_PLACEHOLDER
    assert sanitized["tokens"]["refresh_token"] == MASK_PLACEHOLDER
    assert sanitized["tokens"]["token_type"] == "bearer"
    assert sanitized["nested_list"][0]["api_key"] == MASK_PLACEHOLDER
    assert sanitized["nested_list"][0]["amount"] == "250.00"
    assert FAKE_JWT not in sanitized["nested_list"][1]
    assert MASK_PLACEHOLDER in sanitized["nested_list"][1]


@pytest.mark.unit
def test_mask_headers_and_url_redact_auth_cookies_and_query_tokens() -> None:
    headers = {
        "Authorization": f"Bearer {FAKE_JWT}",
        "Cookie": "session_id=topsecretcookie",
        "Set-Cookie": "refresh= rawcookievalue; HttpOnly",
        "X-Request-Id": "req-101",
    }
    masked_hdrs = mask_headers(headers)

    assert masked_hdrs["Authorization"] == MASK_PLACEHOLDER
    assert masked_hdrs["Cookie"] == MASK_PLACEHOLDER
    assert masked_hdrs["Set-Cookie"] == MASK_PLACEHOLDER
    assert masked_hdrs["X-Request-Id"] == "req-101"

    dirty_url = (
        f"ws://user:dbpass123@127.0.0.1:8000/api/v1/ws/accounts/123?token={FAKE_JWT}&mode=live"
    )
    clean_url = mask_url(dirty_url)
    assert "dbpass123" not in clean_url
    assert FAKE_JWT not in clean_url
    assert "mode=live" in clean_url


@pytest.mark.unit
def test_mask_string_and_json_text_with_extra_secrets() -> None:
    custom_secret = "CustomAdminBootstrapSecret99"
    raw_exc_text = (
        f"Connection failed for Bearer {FAKE_JWT} with custom={custom_secret} "
        'and "password": "PlainTextLoginPass"'
    )
    sanitized = mask_string(raw_exc_text, extra_secrets=[custom_secret])

    assert FAKE_JWT not in sanitized
    assert custom_secret not in sanitized
    assert "PlainTextLoginPass" not in sanitized

    raw_json = '{"access_token": "abc.def.ghi", "balance": "500.00"}'
    masked_json = mask_json_text(raw_json)
    assert "abc.def.ghi" not in masked_json
    assert '"500.00"' in masked_json


@pytest.mark.unit
def test_build_masked_curl_never_leaks_credentials() -> None:
    request = httpx.Request(
        method="POST",
        url="http://127.0.0.1:8000/api/v1/auth/login?api_key=leak123",
        headers={
            "Authorization": f"Bearer {FAKE_JWT}",
            "Cookie": "sid=secret_cookie_val",
            "Idempotency-Key": "idem-key-001",
        },
        json={"email": "user@ledgerflow.test", "password": "MyRawPassword!1"},
    )

    curl_cmd = build_masked_curl(request)

    assert "curl -X POST" in curl_cmd
    assert "idem-key-001" in curl_cmd
    assert "user@ledgerflow.test" in curl_cmd
    assert FAKE_JWT not in curl_cmd
    assert "secret_cookie_val" not in curl_cmd
    assert "MyRawPassword!1" not in curl_cmd
    assert "leak123" not in curl_cmd


@pytest.mark.unit
def test_masking_handles_jwt_ending_with_hyphen_sensitive_lists_and_unquoted_kv() -> None:
    jwt_ending_hyphen = (
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
        "eyJzdWIiOiIxMjM0NTY3ODkwIn0."
        "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5-"
    )
    text = f"Auth failed for token {jwt_ending_hyphen} and password=PlainDsnPassword99 in log"
    masked_text = mask_string(text)
    assert jwt_ending_hyphen not in masked_text
    assert "PlainDsnPassword99" not in masked_text

    payload = {
        "passwords": ["raw_pass_1", "raw_pass_2"],
        "tokens": [
            "opaque_non_jwt_token",
            {"access_token": "nested_tok", "token_type": "bearer"},
        ],
    }
    sanitized = mask_data(payload)
    assert sanitized["passwords"] == [MASK_PLACEHOLDER, MASK_PLACEHOLDER]
    assert sanitized["tokens"][0] == MASK_PLACEHOLDER
    assert sanitized["tokens"][1]["access_token"] == MASK_PLACEHOLDER
    assert sanitized["tokens"][1]["token_type"] == "bearer"
