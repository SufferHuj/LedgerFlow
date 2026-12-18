import asyncio
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

import bcrypt
import jwt

from app.config import get_settings
from app.core.exceptions import AuthenticationError

TokenType = Literal["access", "refresh"]

_MAX_BCRYPT_PASSWORD_BYTES = 72
# Precomputed valid bcrypt hash (rounds=4) used for constant-time dummy checks when an email
# does not exist, preventing timing-based user enumeration on /api/v1/auth/login.
_DUMMY_PASSWORD_HASH: str = bcrypt.hashpw(
    b"ledgerflow-dummy-password-constant-time",
    bcrypt.gensalt(rounds=4),
).decode("utf-8")


@dataclass(frozen=True, slots=True)
class TokenPayload:
    user_id: uuid.UUID
    role: str
    token_type: TokenType
    jti: str
    exp: int


@dataclass(frozen=True, slots=True)
class IssuedToken:
    token: str
    jti: str
    expires_at: datetime


def _hash_password_sync(password: str, rounds: int) -> str:
    raw = password.encode("utf-8")
    salt = bcrypt.gensalt(rounds=rounds)
    return bcrypt.hashpw(raw, salt).decode("utf-8")


def _verify_password_sync(plain_password: str, password_hash: str) -> bool:
    raw = plain_password.encode("utf-8")
    if len(raw) > _MAX_BCRYPT_PASSWORD_BYTES:
        return False
    try:
        return bcrypt.checkpw(raw, password_hash.encode("utf-8"))
    except ValueError:
        return False


async def hash_password(password: str) -> str:
    settings = get_settings()
    return await asyncio.to_thread(_hash_password_sync, password, settings.bcrypt_rounds)


async def verify_password(plain_password: str, password_hash: str) -> bool:
    return await asyncio.to_thread(_verify_password_sync, plain_password, password_hash)


async def verify_dummy_password(plain_password: str) -> None:
    """Burn equivalent bcrypt verification work when a user record is absent."""
    settings = get_settings()
    if settings.bcrypt_rounds <= 4:
        await asyncio.to_thread(_verify_password_sync, plain_password, _DUMMY_PASSWORD_HASH)
    else:
        await hash_password(plain_password[:64] or "dummy-fallback-pw")


def _issue_token(
    user_id: uuid.UUID,
    role: str,
    token_type: TokenType,
    expires_delta: timedelta,
) -> IssuedToken:
    settings = get_settings()
    now = datetime.now(UTC)
    expires_at = now + expires_delta
    jti = str(uuid.uuid4())
    payload = {
        "sub": str(user_id),
        "role": role,
        "type": token_type,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
        "jti": jti,
    }
    encoded = jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return IssuedToken(token=encoded, jti=jti, expires_at=expires_at)


def create_access_token(user_id: uuid.UUID, role: str) -> str:
    settings = get_settings()
    return _issue_token(
        user_id=user_id,
        role=role,
        token_type="access",
        expires_delta=timedelta(minutes=settings.access_token_expire_minutes),
    ).token


def issue_refresh_token(user_id: uuid.UUID, role: str) -> IssuedToken:
    settings = get_settings()
    return _issue_token(
        user_id=user_id,
        role=role,
        token_type="refresh",
        expires_delta=timedelta(days=settings.refresh_token_expire_days),
    )


def create_refresh_token(user_id: uuid.UUID, role: str) -> str:
    return issue_refresh_token(user_id=user_id, role=role).token


def decode_token(token: str, expected_type: TokenType = "access") -> TokenPayload:
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "role", "type", "exp", "jti"]},
        )
    except jwt.PyJWTError as exc:
        raise AuthenticationError("Invalid or expired token.") from exc

    token_type = payload.get("type")
    if token_type != expected_type:
        raise AuthenticationError(f"Expected '{expected_type}' token.")

    try:
        user_id = uuid.UUID(str(payload["sub"]))
        exp_ts = int(payload["exp"])
    except (KeyError, ValueError, TypeError) as exc:
        raise AuthenticationError("Invalid token claims.") from exc

    role = str(payload.get("role", ""))
    jti = str(payload.get("jti", ""))
    if not role or not jti:
        raise AuthenticationError("Invalid token claims.")

    return TokenPayload(
        user_id=user_id,
        role=role,
        token_type=expected_type,
        jti=jti,
        exp=exp_ts,
    )
