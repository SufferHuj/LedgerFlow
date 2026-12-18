import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from websockets.exceptions import ConnectionClosed

from app.db.models import User
from framework.clients.accounts_client import AccountsClient
from framework.clients.auth_client import AuthClient
from framework.factories.payloads import make_user_credentials
from framework.http.requester import AsyncRequester
from framework.models.contracts import ApiErrorContract
from framework.utils.seed import SeededDataGenerator
from framework.ws.client import AsyncWSClient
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

    # One-time rotation: replaying the consumed refresh token must fail with 401
    await auth_client.refresh_raw(refresh_token=tokens.refresh_token, expected_status=401)

    # Explicit logout revokes the new refresh token (204 -> subsequent refresh/logout returns 401)
    await auth_client.logout(refresh_token=refreshed.refresh_token)
    await auth_client.refresh_raw(refresh_token=refreshed.refresh_token, expected_status=401)
    await auth_client.logout_raw(refresh_token=refreshed.refresh_token, expected_status=401)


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


@pytest.mark.api
async def test_auth_rejects_expired_forged_jwt_and_enforces_security_headers(
    auth_client: AuthClient,
    requester: AsyncRequester,
    user_factory: UserActorFactory,
) -> None:
    actor = await user_factory("jwt_sec")
    now = datetime.now(UTC)

    expired_like_forged = jwt.encode(
        {
            "sub": str(actor.user.id),
            "role": "USER",
            "type": "access",
            "iat": int((now - timedelta(hours=2)).timestamp()),
            "exp": int((now - timedelta(hours=1)).timestamp()),
            "jti": str(uuid.uuid4()),
        },
        "wrong-signing-secret-key-at-least-32-bytes!!",
        algorithm="HS256",
    )
    await auth_client.me_raw(access_token=expired_like_forged, expected_status=401)

    # Tampered signature on a real valid JWT must fail with 401
    head, body, sig = actor.access_token.split(".")
    flipped_sig = ("A" if sig[0] != "A" else "B") + sig[1:]
    await auth_client.me_raw(access_token=f"{head}.{body}.{flipped_sig}", expected_status=401)

    # Verify security headers and X-Request-Id correlation echo
    resp = await requester.request_raw(
        "GET",
        "/api/v1/auth/me",
        headers={
            "Authorization": f"Bearer {actor.access_token}",
            "X-Request-Id": "qa-trace-2026-001",
        },
        expected_status=200,
    )
    assert resp.headers.get("X-Request-Id") == "qa-trace-2026-001"
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("Cache-Control") == "no-store"


@pytest.mark.api
async def test_deactivated_user_is_blocked_across_rest_and_websocket(
    auth_client: AuthClient,
    accounts_client: AccountsClient,
    ws_client: AsyncWSClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    user_factory: UserActorFactory,
) -> None:
    actor = await user_factory("deactivated")
    acc = await accounts_client.create_account(access_token=actor.access_token, currency="RUB")

    async with db_session_factory() as session:
        await session.execute(update(User).where(User.id == actor.user.id).values(is_active=False))
        await session.commit()

    me_resp = await auth_client.me_raw(access_token=actor.access_token, expected_status=403)
    assert ApiErrorContract.model_validate(me_resp.json()).code == "user_inactive"

    login_resp = await auth_client.login_raw(
        {"email": actor.user.email, "password": actor.password},
        expected_status=403,
    )
    assert ApiErrorContract.model_validate(login_resp.json()).code == "user_inactive"

    refresh_resp = await auth_client.refresh_raw(
        refresh_token=actor.refresh_token,
        expected_status=403,
    )
    assert ApiErrorContract.model_validate(refresh_resp.json()).code == "user_inactive"

    with pytest.raises(ConnectionClosed) as ws_exc:
        async with ws_client.connect_account(acc.id, access_token=actor.access_token) as stream:
            await stream.next_event()
    assert ws_exc.value.rcvd is not None
    assert ws_exc.value.rcvd.code == 1008
