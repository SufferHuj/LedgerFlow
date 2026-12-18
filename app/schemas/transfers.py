import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.db.models import Currency
from app.schemas.common import MoneyInput, MoneyStr, SafeStr


class TransferCreateRequest(BaseModel):
    from_account_id: uuid.UUID
    to_account_id: uuid.UUID
    amount: MoneyInput
    description: SafeStr | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def validate_distinct_accounts(self) -> "TransferCreateRequest":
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
