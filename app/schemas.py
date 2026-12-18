import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from email_validator import EmailNotValidError, validate_email
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    WithJsonSchema,
    model_validator,
)

from app.db.models import AccountStatus, Currency, EntryDirection, OperationType, UserRole


def reject_nul_bytes(value: str) -> str:
    if "\x00" in value:
        raise ValueError("String must not contain NUL bytes.")
    return value


def _check_bcrypt_length(value: str) -> str:
    if len(value.encode("utf-8")) > 72:
        raise ValueError("Password must not exceed 72 UTF-8 bytes.")
    return value


def _validate_rfc_email(value: str) -> str:
    reject_nul_bytes(value)
    try:
        info = validate_email(value, check_deliverability=False, test_environment=True)
    except EmailNotValidError as exc:
        raise ValueError(str(exc)) from exc
    return str(info.normalized)


SafeStr = Annotated[str, StringConstraints(pattern=r"^[^\x00]*$"), AfterValidator(reject_nul_bytes)]
NonBlankStr = Annotated[
    str,
    StringConstraints(pattern=r"^[^\x00]*\S[^\x00]*$"),
    AfterValidator(reject_nul_bytes),
]
SafeEmail = Annotated[
    str,
    AfterValidator(_validate_rfc_email),
    WithJsonSchema({"type": "string", "format": "email", "maxLength": 254}),
]
PasswordInput = Annotated[
    str,
    StringConstraints(min_length=8, max_length=64, pattern=r"^[\x20-\x7E]{8,64}$"),
    AfterValidator(reject_nul_bytes),
    AfterValidator(_check_bcrypt_length),
]
MoneyInput = Annotated[
    Decimal,
    Field(
        gt=Decimal("0.00"),
        le=Decimal("1000000000.00"),
        max_digits=18,
        decimal_places=2,
        allow_inf_nan=False,
    ),
]
MoneyStr = Annotated[
    Decimal,
    PlainSerializer(lambda v: f"{v:.2f}", return_type=str, when_used="json"),
]


class ErrorResponse(BaseModel):
    code: str
    detail: str


class HealthResponse(BaseModel):
    status: str
    database: str
    version: str


class RegisterRequest(BaseModel):
    email: SafeEmail
    password: PasswordInput
    full_name: NonBlankStr = Field(min_length=1, max_length=120)


class LoginRequest(BaseModel):
    email: SafeEmail
    password: SafeStr = Field(min_length=1, max_length=128)


class RefreshTokenRequest(BaseModel):
    refresh_token: NonBlankStr = Field(min_length=10, max_length=2048)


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


class AccountCreateRequest(BaseModel):
    currency: Currency


class DepositRequest(BaseModel):
    amount: MoneyInput


class AccountStatusUpdateRequest(BaseModel):
    status: AccountStatus


class AccountResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    currency: Currency
    balance: MoneyStr
    status: AccountStatus
    created_at: datetime


class LedgerEntryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    account_id: uuid.UUID
    transfer_id: uuid.UUID | None
    operation_type: OperationType
    direction: EntryDirection
    amount: MoneyStr
    balance_after: MoneyStr
    created_at: datetime


class LedgerPageResponse(BaseModel):
    account_id: uuid.UUID
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)
    items: list[LedgerEntryResponse]


class TransferCreateRequest(BaseModel):
    from_account_id: uuid.UUID
    to_account_id: uuid.UUID
    amount: MoneyInput
    description: SafeStr | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def check_distinct_accounts(self) -> "TransferCreateRequest":
        if self.from_account_id == self.to_account_id:
            raise ValueError("Source and destination accounts must be different.")
        return self


class TransferResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    from_account_id: uuid.UUID
    to_account_id: uuid.UUID
    amount: MoneyStr
    currency: Currency
    idempotency_key: str
    description: str | None
    initiated_by: uuid.UUID
    created_at: datetime
