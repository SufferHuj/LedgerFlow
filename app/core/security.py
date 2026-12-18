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


@dataclass(frozen=True, slots=True)
class TokenPayload:
    user_id: uuid.UUID
    role: str
    token_type: TokenType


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


def _create_token(
    user_id: uuid.UUID, role: str, token_type: TokenType, expires_delta: timedelta
) -> str:
    settings = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "role": role,
        "type": token_type,
        "iat": int(now.timestamp()),
        "exp": int((now + expires_delta).timestamp()),
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def create_access_token(user_id: uuid.UUID, role: str) -> str:
    settings = get_settings()
    return _create_token(
        user_id=user_id,
        role=role,
        token_type="access",
        expires_delta=timedelta(minutes=settings.access_token_expire_minutes),
    )


def create_refresh_token(user_id: uuid.UUID, role: str) -> str:
    settings = get_settings()
    return _create_token(
        user_id=user_id,
        role=role,
        token_type="refresh",
        expires_delta=timedelta(days=settings.refresh_token_expire_days),
    )


def decode_token(token: str, expected_type: TokenType = "access") -> TokenPayload:
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "role", "type", "exp"]},
        )
    except jwt.PyJWTError as exc:
        raise AuthenticationError("Invalid or expired token.") from exc

    token_type = payload.get("type")
    if token_type != expected_type:
        raise AuthenticationError(f"Expected '{expected_type}' token.")

    try:
        user_id = uuid.UUID(str(payload["sub"]))
    except (KeyError, ValueError) as exc:
        raise AuthenticationError("Invalid token subject.") from exc

    role = str(payload.get("role", ""))
    if not role:
        raise AuthenticationError("Invalid token role.")

    return TokenPayload(user_id=user_id, role=role, token_type=expected_type)
