import httpx
import pytest
import respx
from pydantic import BaseModel

from framework.requester import AsyncRequester, ContractValidationError, UnexpectedStatusError


class AccountStub(BaseModel):
    id: str
    balance: str


@pytest.mark.unit
async def test_requester_parses_pydantic_model() -> None:
    with respx.mock(base_url="http://ledgerflow.mock") as mock:
        mock.get("/api/v1/accounts/acc-1").mock(
            return_value=httpx.Response(200, json={"id": "acc-1", "balance": "1250.00"})
        )
        async with httpx.AsyncClient(base_url="http://ledgerflow.mock") as client:
            model = await AsyncRequester(client).request_model(
                "GET",
                "/api/v1/accounts/acc-1",
                response_model=AccountStub,
            )

    assert model == AccountStub(id="acc-1", balance="1250.00")


@pytest.mark.unit
async def test_requester_redacts_secrets_in_errors() -> None:
    jwt_val = (
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
        "eyJzdWIiOiI5OTkifQ."
        "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
    )
    with respx.mock(base_url="http://ledgerflow.mock") as mock:
        mock.post("/api/v1/auth/login").mock(
            return_value=httpx.Response(401, json={"detail": "Invalid", "token": jwt_val})
        )
        mock.get("/api/v1/accounts/broken").mock(
            return_value=httpx.Response(200, json={"id": "acc-1", "access_token": "inline_tok"})
        )
        async with httpx.AsyncClient(base_url="http://ledgerflow.mock") as client:
            req = AsyncRequester(client, max_retries=0)

            with pytest.raises(UnexpectedStatusError) as status_exc:
                await req.request(
                    "POST",
                    "/api/v1/auth/login",
                    headers={"Authorization": f"Bearer {jwt_val}"},
                    json_body={"email": "bob@ledgerflow.io", "password": "TopSecretPassword!777"},
                    expected_status=200,
                )
            assert status_exc.value.status_code == 401
            assert jwt_val not in str(status_exc.value)
            assert "TopSecretPassword!777" not in str(status_exc.value)

            with pytest.raises(ContractValidationError) as contract_exc:
                await req.request_model(
                    "GET", "/api/v1/accounts/broken", response_model=AccountStub
                )
            assert "inline_tok" not in str(contract_exc.value)
            assert "***REDACTED***" in str(contract_exc.value)


@pytest.mark.unit
async def test_requester_retry_policy_respects_idempotency() -> None:
    with respx.mock(base_url="http://ledgerflow.mock") as mock:
        get_route = mock.get("/health").mock(
            side_effect=[httpx.Response(503, json={}), httpx.Response(200, json={"status": "ok"})]
        )
        idem_post = mock.post("/api/v1/transfers").mock(
            side_effect=[
                httpx.ConnectError("transient drop"),
                httpx.Response(201, json={"id": "tx-1", "balance": "900.00"}),
            ]
        )
        unsafe_post = mock.post("/api/v1/auth/register").mock(
            return_value=httpx.Response(503, json={"detail": "overload"})
        )

        async with httpx.AsyncClient(base_url="http://ledgerflow.mock") as client:
            req = AsyncRequester(client, max_retries=2, retry_backoff=0.01)

            await req.request("GET", "/health", expected_status=200)
            await req.request(
                "POST",
                "/api/v1/transfers",
                headers={"Idempotency-Key": "retry-safe-1"},
                json_body={"amount": "100.00"},
                expected_status=201,
            )
            resp_unsafe = await req.request("POST", "/api/v1/auth/register", json_body={})

    assert get_route.call_count == 2
    assert idem_post.call_count == 2
    assert resp_unsafe.status_code == 503
    assert unsafe_post.call_count == 1
