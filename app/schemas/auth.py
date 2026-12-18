import uuid
from datetime import datetime
from typing import Annotated

from email_validator import EmailNotValidError, validate_email
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    WithJsonSchema,
)

from app.db.models import UserRole
from app.schemas.common import (
    NonBlankSafeStr,
    SafeStr,
    reject_nul_bytes,
    validate_utf8_max_72_bytes,
)


def _validate_rfc_email(value: str) -> str:
    reject_nul_bytes(value)
    try:
        info = validate_email(
            value,
            check_deliverability=False,
            test_environment=True,
        )
    except EmailNotValidError as exc:
        raise ValueError(str(exc)) from exc
    return str(info.normalized)


SafeEmail = Annotated[
    str,
    AfterValidator(_validate_rfc_email),
    WithJsonSchema({"type": "string", "format": "email", "maxLength": 254}),
]

PasswordInput = Annotated[
    str,
    StringConstraints(min_length=8, max_length=64, pattern=r"^[\x20-\x7E]{8,64}$"),
    AfterValidator(reject_nul_bytes),
    AfterValidator(validate_utf8_max_72_bytes),
]


class RegisterRequest(BaseModel):
    email: SafeEmail
    password: PasswordInput
    full_name: NonBlankSafeStr = Field(min_length=1, max_length=120)


class LoginRequest(BaseModel):
    email: SafeEmail
    password: SafeStr = Field(min_length=1, max_length=128)


class RefreshTokenRequest(BaseModel):
    refresh_token: NonBlankSafeStr = Field(min_length=10, max_length=2048)


class TokenPairResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    role: UserRole
    is_active: bool
    created_at: datetime
