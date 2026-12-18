import httpx
import pytest
import schemathesis
from hypothesis import HealthCheck
from hypothesis import settings as hypothesis_settings
from schemathesis.specs.openapi.schemas import OpenApiSchema

from framework.config import TestSettings
from framework.factories.payloads import make_user_credentials
from framework.utils.seed import SeededDataGenerator


@pytest.fixture(scope="module")
def openapi_schema(test_settings: TestSettings) -> OpenApiSchema:
    return schemathesis.openapi.from_url(
        f"{test_settings.base_url}/openapi.json",
        wait_for_schema=10.0,
    )


@pytest.fixture(scope="module")
def contract_auth_headers(
    test_settings: TestSettings,
    session_seed: int,
    worker_id: str,
) -> dict[str, str]:
    gen = SeededDataGenerator(seed=session_seed + 777, worker_id=worker_id)
    creds = make_user_credentials(gen, prefix="contract")
    with httpx.Client(
        base_url=test_settings.base_url,
        timeout=test_settings.http_timeout,
    ) as client:
        reg_resp = client.post("/api/v1/auth/register", json=creds.to_register_payload())
        assert reg_resp.status_code == 201, reg_resp.text
        login_resp = client.post("/api/v1/auth/login", json=creds.to_login_payload())
        assert login_resp.status_code == 200, login_resp.text
        access_token = login_resp.json()["access_token"]
    return {"Authorization": f"Bearer {access_token}"}


schema = schemathesis.pytest.from_fixture("openapi_schema")


@pytest.mark.contract
def test_openapi_specification_structure_and_security_scheme(
    openapi_schema: OpenApiSchema,
) -> None:
    raw = openapi_schema.raw_schema
    assert str(raw.get("openapi", "")).startswith("3.1")
    assert raw["info"]["title"] == "LedgerFlow API"

    security_schemes = raw.get("components", {}).get("securitySchemes", {})
    assert "HTTPBearer" in security_schemes
    assert security_schemes["HTTPBearer"]["scheme"] == "bearer"

    expected_paths = {
        "/health",
        "/api/v1/auth/register",
        "/api/v1/auth/login",
        "/api/v1/auth/refresh",
        "/api/v1/auth/me",
        "/api/v1/accounts",
        "/api/v1/accounts/{account_id}",
        "/api/v1/accounts/{account_id}/deposit",
        "/api/v1/accounts/{account_id}/status",
        "/api/v1/accounts/{account_id}/ledger",
        "/api/v1/transfers",
        "/api/v1/transfers/{transfer_id}",
    }
    assert expected_paths.issubset(set(raw["paths"].keys()))


@pytest.mark.contract
@schema.parametrize()
@hypothesis_settings(
    max_examples=15,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
def test_openapi_endpoints_conform_to_contract(
    case: schemathesis.Case,
    contract_auth_headers: dict[str, str],
) -> None:
    # Preserve fuzzed Authorization headers on negative auth cases; inject valid Bearer token
    # when Schemathesis generates an authenticated or default case without Authorization.
    headers = dict(case.headers) if case.headers else {}
    if "Authorization" not in headers and "authorization" not in headers:
        headers.update(contract_auth_headers)
    case.call_and_validate(headers=headers)
