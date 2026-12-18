from decimal import Decimal
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, PlainSerializer, StringConstraints


def reject_nul_bytes(value: str) -> str:
    if "\x00" in value:
        raise ValueError("String must not contain NUL bytes.")
    return value


def validate_utf8_max_72_bytes(value: str) -> str:
    if len(value.encode("utf-8")) > 72:
        raise ValueError("Password must not exceed 72 UTF-8 bytes.")
    return value


SafeStr = Annotated[
    str,
    StringConstraints(pattern=r"^[^\x00]*$"),
    AfterValidator(reject_nul_bytes),
]

NonBlankSafeStr = Annotated[
    str,
    StringConstraints(pattern=r"^[^\x00]*\S[^\x00]*$"),
    AfterValidator(reject_nul_bytes),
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
