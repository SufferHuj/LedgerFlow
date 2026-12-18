import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import AccountStatus, Currency, EntryDirection, OperationType
from app.schemas.common import MoneyInput, MoneyStr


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
