import pytest

from framework.clients.auth_client import AuthClient
from framework.factories.payloads import make_user_credentials
from framework.models.contracts import ApiErrorContract
from framework.utils.seed import SeededDataGenerator
from tests.conftest import UserActorFactory


@pytest.mark.api
async def test_health_endpoint_returns_connected_status(auth_client: AuthClient) -> None:
    health = await auth_client.check_health()
    assert health.status == "ok"
    assert health.database == "connected"


@pytest.mark.api
async def test_auth_register_login_me_and_refresh_flow(
    auth_client: AuthClient,
    data_generator: SeededDataGenerator,
) -> None:
    creds = make_user_credentials(data_generator, prefix="authflow")
    created_user = await auth_client.register(
        email=creds.email.upper(),
        password=creds.password,
        full_name=creds.full_name,
    )
    assert created_user.email == creds.email.lower()
    assert created_user.role == "USER"
    assert created_user.is_active is True

    tokens = await auth_client.login(email=creds.email, password=creds.password)
    me = await auth_client.me(access_token=tokens.access_token)
    assert me.id == created_user.id

    refreshed = await auth_client.refresh(refresh_token=tokens.refresh_token)
    assert refreshed.access_token != tokens.access_token
    me_after_refresh = await auth_client.me(access_token=refreshed.access_token)
    assert me_after_refresh.id == created_user.id


@pytest.mark.api
async def test_auth_duplicate_email_and_invalid_credentials(
    auth_client: AuthClient,
    user_factory: UserActorFactory,
) -> None:
    actor = await user_factory("dupauth")

    dup_resp = await auth_client.register_raw(
        {
            "email": actor.user.email,
            "password": actor.password,
            "full_name": "Duplicate Person",
        },
        expected_status=409,
    )
    dup_err = ApiErrorContract.model_validate(dup_resp.json())
    assert dup_err.code == "email_already_exists"

    bad_login = await auth_client.login_raw(
        {"email": actor.user.email, "password": "WrongPassword!999"},
        expected_status=401,
    )
    ApiErrorContract.model_validate(bad_login.json())


@pytest.mark.api
async def test_auth_rejects_token_type_confusion_and_missing_bearer(
    auth_client: AuthClient,
    user_factory: UserActorFactory,
) -> None:
    actor = await user_factory("tokconfusion")

    # Refresh token must NOT be accepted as an access Bearer token
    await auth_client.me_raw(access_token=actor.refresh_token, expected_status=401)
    # Access token must NOT be accepted on /auth/refresh
    await auth_client.refresh_raw(refresh_token=actor.access_token, expected_status=401)
    # Missing Authorization header -> 401
    no_auth = await auth_client.me_raw(access_token=None, expected_status=401)
    assert "Bearer" in no_auth.headers.get("WWW-Authenticate", "")


@pytest.mark.api
async def test_auth_rejects_nul_bytes_and_overlong_utf8_passwords(
    auth_client: AuthClient,
    data_generator: SeededDataGenerator,
) -> None:
    # NUL byte in string fields must be rejected with 422 before hitting PostgreSQL
    await auth_client.register_raw(
        {
            "email": data_generator.unique_email("nul"),
            "password": "ValidPassword!123",
            "full_name": "Bad\x00Name",
        },
        expected_status=422,
    )

    # 30 4-byte emojis = 120 UTF-8 bytes (> 72-byte bcrypt limit) must return 422, not 500
    await auth_client.register_raw(
        {
            "email": data_generator.unique_email("utf8pw"),
            "password": "🔐" * 30,
            "full_name": "Emoji Password User",
        },
        expected_status=422,
    )
