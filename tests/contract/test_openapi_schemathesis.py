import httpx
import pytest
import schemathesis
from hypothesis import HealthCheck
from hypothesis import settings as hypothesis_settings
from schemathesis.specs.openapi.schemas import OpenApiSchema

from framework.config import TestSettings
from framework.seed import SeededDataGenerator


@pytest.fixture(scope="module")
def openapi_schema(test_settings: TestSettings) -> OpenApiSchema:
    return schemathesis.openapi.from_url(
        f"{test_settings.base_url}/openapi.json",
        wait_for_schema=10.0,
    )


@pytest.fixture(scope="module")
def contract_tokens(
    test_settings: TestSettings,
    session_seed: int,
    worker_id: str,
) -> tuple[str, str]:
    creds = SeededDataGenerator(session_seed + 777, worker_id).user_credentials("contract")
    with httpx.Client(base_url=test_settings.base_url, timeout=test_settings.http_timeout) as c:
        assert c.post("/api/v1/auth/register", json=creds.register_payload()).status_code == 201
        user_tok = str(
            c.post("/api/v1/auth/login", json=creds.login_payload()).json()["access_token"]
        )
        admin_tok = str(
            c.post(
                "/api/v1/auth/login",
                json={"email": test_settings.admin_email, "password": test_settings.admin_password},
            ).json()["access_token"]
        )
    return user_tok, admin_tok


schema = schemathesis.pytest.from_fixture("openapi_schema")


@pytest.mark.contract
def test_openapi_spec_declares_auth_and_routes(openapi_schema: OpenApiSchema) -> None:
    raw = openapi_schema.raw_schema
    assert str(raw.get("openapi", "")).startswith("3.1")
    assert raw["info"]["title"] == "LedgerFlow API"
    assert raw["components"]["securitySchemes"]["HTTPBearer"]["scheme"] == "bearer"

    expected = {
        "/health",
        "/api/v1/auth/register",
        "/api/v1/auth/login",
        "/api/v1/auth/refresh",
        "/api/v1/auth/logout",
        "/api/v1/auth/me",
        "/api/v1/accounts",
        "/api/v1/accounts/{account_id}",
        "/api/v1/accounts/{account_id}/deposit",
        "/api/v1/accounts/{account_id}/status",
        "/api/v1/accounts/{account_id}/ledger",
        "/api/v1/transfers",
        "/api/v1/transfers/{transfer_id}",
    }
    assert expected.issubset(raw["paths"].keys())


@pytest.mark.contract
@schema.parametrize()
@hypothesis_settings(
    max_examples=15,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
def test_openapi_contract_fuzzing(
    case: schemathesis.Case,
    contract_tokens: tuple[str, str],
) -> None:
    user_tok, admin_tok = contract_tokens
    headers = dict(case.headers) if case.headers else {}
    if "Authorization" not in headers and "authorization" not in headers:
        tok = admin_tok if case.path == "/api/v1/accounts/{account_id}/status" else user_tok
        headers["Authorization"] = f"Bearer {tok}"
    case.call_and_validate(headers=headers)
