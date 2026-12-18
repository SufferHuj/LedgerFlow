import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from websockets.exceptions import ConnectionClosed

from app.db.models import User
from framework.api import LedgerApi
from framework.contracts import ApiErrorContract
from framework.seed import SeededDataGenerator
from framework.ws import AsyncWSClient
from tests.conftest import UserFactory


@pytest.mark.api
async def test_health_ok(api: LedgerApi) -> None:
    res = await api.health()
    assert res.status == "ok" and res.database == "connected"


@pytest.mark.api
async def test_auth_lifecycle_rotation_and_logout(
    api: LedgerApi,
    data_gen: SeededDataGenerator,
) -> None:
    creds = data_gen.user_credentials("auth")
    created = await api.register(
        email=creds.email.upper(),
        password=creds.password,
        full_name=creds.full_name,
    )
    assert created.email == creds.email.lower() and created.role == "USER"

    tokens = await api.login(email=creds.email, password=creds.password)
    assert (await api.with_token(tokens.access_token).me()).id == created.id

    rotated = await api.refresh(tokens.refresh_token)
    assert rotated.access_token != tokens.access_token
    assert (await api.with_token(rotated.access_token).me()).id == created.id

    # Reusing already rotated refresh token or revoked token after logout must fail with 401
    await api.raw(
        "POST",
        "/api/v1/auth/refresh",
        json_body={"refresh_token": tokens.refresh_token},
        expected_status=401,
    )
    await api.logout(rotated.refresh_token)
    await api.raw(
        "POST",
        "/api/v1/auth/refresh",
        json_body={"refresh_token": rotated.refresh_token},
        expected_status=401,
    )
    await api.raw(
        "POST",
        "/api/v1/auth/logout",
        json_body={"refresh_token": rotated.refresh_token},
        expected_status=401,
    )


@pytest.mark.api
async def test_auth_negative_credentials_and_token_confusion(
    api: LedgerApi,
    user_factory: UserFactory,
    data_gen: SeededDataGenerator,
) -> None:
    actor = await user_factory("auth_neg")

    dup = await api.raw(
        "POST",
        "/api/v1/auth/register",
        json_body={"email": actor.user.email, "password": actor.password, "full_name": "Dup"},
        expected_status=409,
    )
    assert ApiErrorContract.model_validate(dup.json()).code == "email_already_exists"

    bad_pw = await api.raw(
        "POST",
        "/api/v1/auth/login",
        json_body={"email": actor.user.email, "password": "WrongPassword!999"},
        expected_status=401,
    )
    ApiErrorContract.model_validate(bad_pw.json())

    # Token type confusion and missing auth
    await api.with_token(actor.refresh_token).raw("GET", "/api/v1/auth/me", expected_status=401)
    await api.raw(
        "POST",
        "/api/v1/auth/refresh",
        json_body={"refresh_token": actor.access_token},
        expected_status=401,
    )
    no_auth = await api.raw("GET", "/api/v1/auth/me", expected_status=401, include_auth=False)
    assert "Bearer" in no_auth.headers.get("WWW-Authenticate", "")

    # NUL bytes and >72-byte UTF-8 password must be caught at 422 before Postgres/bcrypt
    for bad_payload in (
        {
            "email": data_gen.unique_email("nul"),
            "password": "ValidPassword!1",
            "full_name": "A\x00B",
        },
        {"email": data_gen.unique_email("utf8"), "password": "🔐" * 30, "full_name": "Emoji"},
    ):
        await api.raw("POST", "/api/v1/auth/register", json_body=bad_payload, expected_status=422)


@pytest.mark.api
async def test_expired_forged_jwt_and_security_headers(
    api: LedgerApi,
    user_factory: UserFactory,
) -> None:
    actor = await user_factory("jwt_sec")
    now = datetime.now(UTC)

    expired_forged = jwt.encode(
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
    await api.with_token(expired_forged).raw("GET", "/api/v1/auth/me", expected_status=401)

    head, body, sig = actor.access_token.split(".")
    tampered = f"{head}.{body}.{('A' if sig[0] != 'A' else 'B') + sig[1:]}"
    await api.with_token(tampered).raw("GET", "/api/v1/auth/me", expected_status=401)

    resp = await actor.api.raw(
        "GET",
        "/api/v1/auth/me",
        headers={"X-Request-Id": "qa-trace-001"},
        expected_status=200,
    )
    assert resp.headers.get("X-Request-Id") == "qa-trace-001"
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("Cache-Control") == "no-store"


@pytest.mark.api
async def test_deactivated_user_blocked_on_rest_and_ws(
    api: LedgerApi,
    ws_client: AsyncWSClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    user_factory: UserFactory,
) -> None:
    actor = await user_factory("deactivated")
    acc = await actor.open_account("RUB")

    async with db_session_factory() as s:
        await s.execute(update(User).where(User.id == actor.user.id).values(is_active=False))
        await s.commit()

    for resp in (
        await actor.api.raw("GET", "/api/v1/auth/me", expected_status=403),
        await api.raw(
            "POST",
            "/api/v1/auth/login",
            json_body={"email": actor.user.email, "password": actor.password},
            expected_status=403,
        ),
        await api.raw(
            "POST",
            "/api/v1/auth/refresh",
            json_body={"refresh_token": actor.refresh_token},
            expected_status=403,
        ),
    ):
        assert ApiErrorContract.model_validate(resp.json()).code == "user_inactive"

    with pytest.raises(ConnectionClosed) as exc:
        async with ws_client.connect_account(acc.id, access_token=actor.access_token) as stream:
            await stream.next_event()
    assert exc.value.rcvd is not None and exc.value.rcvd.code == 1008
