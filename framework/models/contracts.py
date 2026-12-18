import re
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, Field

_MONEY_2DP_RE = re.compile(r"^\d+\.\d{2}$")


def _parse_strict_money_string(value: Any) -> Decimal:
    if not isinstance(value, str) or not _MONEY_2DP_RE.fullmatch(value):
        raise ValueError(
            f"Monetary field in API response must be a string with 2 decimal places, got: {value!r}"
        )
    return Decimal(value)


ContractMoney = Annotated[Decimal, BeforeValidator(_parse_strict_money_string)]
CurrencyLiteral = Literal["RUB", "USD", "EUR"]
RoleLiteral = Literal["USER", "ADMIN"]
AccountStatusLiteral = Literal["ACTIVE", "FROZEN"]


class ApiErrorContract(BaseModel):
    code: str = Field(min_length=1)
    detail: str = Field(min_length=1)


class HealthContract(BaseModel):
    status: Literal["ok"]
    database: Literal["connected"]
    version: str = Field(min_length=1)


class UserContract(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: RoleLiteral
    is_active: bool
    created_at: datetime


class TokenPairContract(BaseModel):
    access_token: str = Field(min_length=20)
    refresh_token: str = Field(min_length=20)
    token_type: Literal["bearer"]


class AccountContract(BaseModel):
    id: uuid.UUID
    owner_id: uuid.UUID
    currency: CurrencyLiteral
    balance: ContractMoney
    status: AccountStatusLiteral
    created_at: datetime


class LedgerEntryContract(BaseModel):
    id: int
    account_id: uuid.UUID
    transfer_id: uuid.UUID | None
    operation_type: Literal["DEPOSIT", "TRANSFER"]
    direction: Literal["DEBIT", "CREDIT"]
    amount: ContractMoney
    balance_after: ContractMoney
    created_at: datetime


class LedgerPageContract(BaseModel):
    account_id: uuid.UUID
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)
    items: list[LedgerEntryContract]


class TransferContract(BaseModel):
    id: uuid.UUID
    from_account_id: uuid.UUID
    to_account_id: uuid.UUID
    amount: ContractMoney
    currency: CurrencyLiteral
    idempotency_key: str
    description: str | None
    initiated_by: uuid.UUID
    created_at: datetime


class WsSubscribedEventContract(BaseModel):
    event: Literal["subscribed"]
    account_id: uuid.UUID
    currency: CurrencyLiteral
    balance: ContractMoney
    status: AccountStatusLiteral


class WsDepositEventContract(BaseModel):
    event: Literal["account.deposited"]
    account_id: uuid.UUID
    currency: CurrencyLiteral
    amount: ContractMoney
    balance_after: ContractMoney
    ledger_entry_id: int = Field(ge=1)


class WsTransferEventContract(BaseModel):
    event: Literal["transfer.debit", "transfer.credit"]
    transfer_id: uuid.UUID
    account_id: uuid.UUID
    counterparty_account_id: uuid.UUID
    currency: CurrencyLiteral
    amount: ContractMoney
    balance_after: ContractMoney
    ledger_entry_id: int = Field(ge=1)


class WsStatusEventContract(BaseModel):
    event: Literal["account.status_changed"]
    account_id: uuid.UUID
    status: AccountStatusLiteral
    balance: ContractMoney
