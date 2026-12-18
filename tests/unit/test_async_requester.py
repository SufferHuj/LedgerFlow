import httpx
import pytest
import respx
from pydantic import BaseModel

from framework.http.requester import (
    AsyncRequester,
    ContractValidationError,
    UnexpectedStatusError,
)


class SampleAccountModel(BaseModel):
    id: str
    balance: str


@pytest.mark.unit
async def test_requester_parses_valid_pydantic_model() -> None:
    with respx.mock(base_url="http://ledgerflow.mock") as respx_mock:
        respx_mock.get("/api/v1/accounts/acc-1").mock(
            return_value=httpx.Response(200, json={"id": "acc-1", "balance": "1250.00"})
        )
        async with httpx.AsyncClient(base_url="http://ledgerflow.mock") as client:
            requester = AsyncRequester(client)
            model = await requester.request_model(
                "GET",
                "/api/v1/accounts/acc-1",
                response_model=SampleAccountModel,
                expected_status=200,
            )

    assert model.id == "acc-1"
    assert model.balance == "1250.00"


@pytest.mark.unit
async def test_requester_redacts_secrets_in_unexpected_status_exception() -> None:
    leaked_jwt = (
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
        "eyJzdWIiOiI5OTkifQ."
        "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
    )
    raw_password = "TopSecretPassword!777"

    with respx.mock(base_url="http://ledgerflow.mock") as respx_mock:
        respx_mock.post("/api/v1/auth/login").mock(
            return_value=httpx.Response(
                401,
                json={"code": "unauthorized", "detail": "Invalid credentials", "token": leaked_jwt},
            )
        )
        async with httpx.AsyncClient(base_url="http://ledgerflow.mock") as client:
            requester = AsyncRequester(client, max_retries=0)
            with pytest.raises(UnexpectedStatusError) as exc_info:
                await requester.request_raw(
                    "POST",
                    "/api/v1/auth/login",
                    headers={"Authorization": f"Bearer {leaked_jwt}"},
                    json_body={"email": "bob@ledgerflow.test", "password": raw_password},
                    expected_status=200,
                )

    err_text = str(exc_info.value)
    assert exc_info.value.status_code == 401
    assert leaked_jwt not in err_text
    assert raw_password not in err_text
    assert "***REDACTED***" in err_text


@pytest.mark.unit
async def test_requester_retries_transient_503_for_get_and_idempotent_post() -> None:
    with respx.mock(base_url="http://ledgerflow.mock") as respx_mock:
        get_route = respx_mock.get("/health").mock(
            side_effect=[
                httpx.Response(503, json={"detail": "warming up"}),
                httpx.Response(200, json={"status": "ok"}),
            ]
        )
        idem_post_route = respx_mock.post("/api/v1/transfers").mock(
            side_effect=[
                httpx.ConnectError("temporary network glitch"),
                httpx.Response(201, json={"id": "tx-1", "balance": "900.00"}),
            ]
        )
        unsafe_post_route = respx_mock.post("/api/v1/auth/register").mock(
            return_value=httpx.Response(503, json={"detail": "overload"})
        )

        async with httpx.AsyncClient(base_url="http://ledgerflow.mock") as client:
            requester = AsyncRequester(client, max_retries=2, retry_backoff=0.01)

            resp_get = await requester.request_raw("GET", "/health", expected_status=200)
            assert resp_get.status_code == 200
            assert get_route.call_count == 2

            resp_idem = await requester.request_raw(
                "POST",
                "/api/v1/transfers",
                headers={"Idempotency-Key": "idem-retry-safe-1"},
                json_body={"amount": "100.00"},
                expected_status=201,
            )
            assert resp_idem.status_code == 201
            assert idem_post_route.call_count == 2

            # Non-idempotent POST without Idempotency-Key must NOT auto-retry by default
            resp_unsafe = await requester.request_raw(
                "POST",
                "/api/v1/auth/register",
                json_body={"email": "x@y.test"},
            )
            assert resp_unsafe.status_code == 503
            assert unsafe_post_route.call_count == 1


@pytest.mark.unit
async def test_requester_raises_contract_validation_error_with_masked_payload() -> None:
    with respx.mock(base_url="http://ledgerflow.mock") as respx_mock:
        respx_mock.get("/api/v1/accounts/broken").mock(
            return_value=httpx.Response(
                200,
                json={"id": "acc-broken", "access_token": "secret_inline_tok"},
            )
        )
        async with httpx.AsyncClient(base_url="http://ledgerflow.mock") as client:
            requester = AsyncRequester(client)
            with pytest.raises(ContractValidationError) as exc_info:
                await requester.request_model(
                    "GET",
                    "/api/v1/accounts/broken",
                    response_model=SampleAccountModel,
                )

    assert "secret_inline_tok" not in str(exc_info.value)
    assert "***REDACTED***" in str(exc_info.value)
