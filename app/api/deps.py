from typing import Annotated

from fastapi import Depends, Header
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AfterValidator, StringConstraints
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AuthenticationError, PermissionDeniedError
from app.core.security import decode_token
from app.db.models import User, UserRole
from app.db.session import get_db_session
from app.schemas.common import reject_nul_bytes

bearer_scheme = HTTPBearer(auto_error=False)


def _validate_non_blank_key(value: str) -> str:
    reject_nul_bytes(value)
    stripped = value.strip()
    if not stripped:
        raise ValueError("Idempotency-Key must not be blank.")
    return stripped


IdempotencyKeyStr = Annotated[
    str,
    StringConstraints(pattern=r"^[^\x00]*\S[^\x00]*$"),
    AfterValidator(_validate_non_blank_key),
]

DbSessionDep = Annotated[AsyncSession, Depends(get_db_session)]


async def get_current_user(
    session: DbSessionDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise AuthenticationError("Missing or invalid Bearer authorization header.")

    token_data = decode_token(credentials.credentials, expected_type="access")
    user = (
        await session.execute(select(User).where(User.id == token_data.user_id))
    ).scalar_one_or_none()
    if user is None:
        raise AuthenticationError("User associated with token does not exist.")
    if not user.is_active:
        raise PermissionDeniedError("User account is deactivated.", code="user_inactive")
    return user


CurrentUserDep = Annotated[User, Depends(get_current_user)]


async def require_admin(current_user: CurrentUserDep) -> User:
    if current_user.role != UserRole.ADMIN.value:
        raise PermissionDeniedError("Administrator role is required.", code="admin_required")
    return current_user


AdminUserDep = Annotated[User, Depends(require_admin)]

RequiredIdempotencyKeyDep = Annotated[
    IdempotencyKeyStr,
    Header(
        alias="Idempotency-Key",
        min_length=1,
        max_length=128,
        description="Unique client-generated key to guarantee idempotent execution.",
    ),
]

OptionalIdempotencyKeyDep = Annotated[
    IdempotencyKeyStr | None,
    Header(
        alias="Idempotency-Key",
        min_length=1,
        max_length=128,
        description="Optional client-generated key for idempotent deposit execution.",
    ),
]
