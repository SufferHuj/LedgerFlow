import httpx
import pytest

from framework.masking import (
    MASK_PLACEHOLDER,
    build_masked_curl,
    mask_data,
    mask_headers,
    mask_json_text,
    mask_string,
    mask_url,
)

SAMPLE_JWT = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJzdWIiOiIxMjM0NTY3ODkwIiwicm9sZSI6IlVTRVIifQ."
    "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
)


@pytest.mark.unit
def test_mask_data_nested_secrets_and_lists() -> None:
    payload = {
        "email": "alice@ledgerflow.io",
        "password": "SuperSecretPassword!42",
        "passwords": ["raw_pass_1", "raw_pass_2"],
        "tokens": {
            "access_token": SAMPLE_JWT,
            "refresh_token": "refresh-raw-secret",
            "token_type": "bearer",
        },
        "nested": [
            {"api_key": "sk_live_99999", "amount": "250.00"},
            f"Authorization: Bearer {SAMPLE_JWT}",
            {"tokens": ["opaque_non_jwt", {"access_token": "nested_tok", "token_type": "bearer"}]},
        ],
    }

    out = mask_data(payload)
    assert out["email"] == "alice@ledgerflow.io"
    assert out["password"] == MASK_PLACEHOLDER
    assert out["passwords"] == [MASK_PLACEHOLDER, MASK_PLACEHOLDER]
    assert out["tokens"] == {
        "access_token": MASK_PLACEHOLDER,
        "refresh_token": MASK_PLACEHOLDER,
        "token_type": "bearer",
    }
    assert out["nested"][0] == {"api_key": MASK_PLACEHOLDER, "amount": "250.00"}
    assert SAMPLE_JWT not in out["nested"][1]
    assert out["nested"][2]["tokens"] == [
        MASK_PLACEHOLDER,
        {"access_token": MASK_PLACEHOLDER, "token_type": "bearer"},
    ]


@pytest.mark.unit
def test_mask_headers_urls_and_edge_strings() -> None:
    hdrs = mask_headers(
        {
            "Authorization": f"Bearer {SAMPLE_JWT}",
            "Cookie": "session_id=topsecret",
            "Set-Cookie": "refresh=rawcookie; HttpOnly",
            "X-Request-Id": "req-101",
        }
    )
    assert hdrs["Authorization"] == MASK_PLACEHOLDER
    assert hdrs["Cookie"] == MASK_PLACEHOLDER
    assert hdrs["Set-Cookie"] == MASK_PLACEHOLDER
    assert hdrs["X-Request-Id"] == "req-101"

    url = mask_url(f"ws://user:dbpass123@127.0.0.1:8000/ws?token={SAMPLE_JWT}&mode=live")
    assert "dbpass123" not in url and SAMPLE_JWT not in url and "mode=live" in url

    jwt_hyphen = SAMPLE_JWT[:-1] + "-"
    raw_log = f"token {jwt_hyphen} failed; password=PlainDsnPassword99 custom=CustomSecret99"
    clean_log = mask_string(raw_log, extra_secrets=["CustomSecret99"])
    assert jwt_hyphen not in clean_log
    assert "PlainDsnPassword99" not in clean_log
    assert "CustomSecret99" not in clean_log

    masked_json = mask_json_text('{"access_token": "abc.def.ghi", "balance": "500.00"}')
    assert "abc.def.ghi" not in masked_json and '"500.00"' in masked_json


@pytest.mark.unit
def test_build_masked_curl_redacts_all_credentials() -> None:
    req = httpx.Request(
        "POST",
        "http://127.0.0.1:8000/api/v1/auth/login?api_key=leak123",
        headers={
            "Authorization": f"Bearer {SAMPLE_JWT}",
            "Cookie": "sid=secret_cookie_val",
            "Idempotency-Key": "idem-key-001",
        },
        json={"email": "user@ledgerflow.io", "password": "MyRawPassword!1"},
    )
    cmd = build_masked_curl(req)

    assert "curl -X POST" in cmd and "idem-key-001" in cmd and "user@ledgerflow.io" in cmd
    for secret in (SAMPLE_JWT, "secret_cookie_val", "MyRawPassword!1", "leak123"):
        assert secret not in cmd
