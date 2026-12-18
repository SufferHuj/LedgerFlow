from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.exceptions import AuthenticationError, ConflictError, PermissionDeniedError
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.db.models import User, UserRole
from app.schemas.auth import LoginRequest, RegisterRequest, TokenPairResponse


async def register_user(session: AsyncSession, payload: RegisterRequest) -> User:
    normalized_email = str(payload.email).strip().lower()
    existing = (
        await session.execute(select(User).where(User.email == normalized_email))
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("User with this email already exists.", code="email_already_exists")

    password_hash = await hash_password(payload.password)
    user = User(
        email=normalized_email,
        password_hash=password_hash,
        full_name=payload.full_name.strip(),
        role=UserRole.USER.value,
        is_active=True,
    )
    session.add(user)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError(
            "User with this email already exists.",
            code="email_already_exists",
        ) from exc

    await session.refresh(user)
    return user


async def authenticate_user(session: AsyncSession, payload: LoginRequest) -> TokenPairResponse:
    normalized_email = str(payload.email).strip().lower()
    user = (
        await session.execute(select(User).where(User.email == normalized_email))
    ).scalar_one_or_none()
    if user is None or not await verify_password(payload.password, user.password_hash):
        raise AuthenticationError("Invalid email or password.")

    if not user.is_active:
        raise PermissionDeniedError("User account is deactivated.", code="user_inactive")

    return TokenPairResponse(
        access_token=create_access_token(user.id, user.role),
        refresh_token=create_refresh_token(user.id, user.role),
    )


async def refresh_user_tokens(session: AsyncSession, refresh_token: str) -> TokenPairResponse:
    token_data = decode_token(refresh_token, expected_type="refresh")
    user = (
        await session.execute(select(User).where(User.id == token_data.user_id))
    ).scalar_one_or_none()
    if user is None:
        raise AuthenticationError("User not found for token.")
    if not user.is_active:
        raise PermissionDeniedError("User account is deactivated.", code="user_inactive")

    return TokenPairResponse(
        access_token=create_access_token(user.id, user.role),
        refresh_token=create_refresh_token(user.id, user.role),
    )


async def ensure_bootstrap_admin(session: AsyncSession) -> None:
    settings = get_settings()
    if not settings.bootstrap_admin_email or not settings.bootstrap_admin_password:
        return

    email = settings.bootstrap_admin_email.strip().lower()
    existing = (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if existing is not None:
        return

    password_hash = await hash_password(settings.bootstrap_admin_password)
    admin = User(
        email=email,
        password_hash=password_hash,
        full_name="LedgerFlow System Admin",
        role=UserRole.ADMIN.value,
        is_active=True,
    )
    session.add(admin)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
