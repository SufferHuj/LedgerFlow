import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from framework.utils.seed import SeededDataGenerator


@dataclass(frozen=True, slots=True)
class UserCredentialsData:
    email: str
    password: str
    full_name: str

    def to_register_payload(self) -> dict[str, str]:
        return {
            "email": self.email,
            "password": self.password,
            "full_name": self.full_name,
        }

    def to_login_payload(self) -> dict[str, str]:
        return {
            "email": self.email,
            "password": self.password,
        }


def make_user_credentials(
    generator: SeededDataGenerator,
    *,
    prefix: str = "qa",
) -> UserCredentialsData:
    return UserCredentialsData(
        email=generator.unique_email(prefix=prefix),
        password=generator.password(),
        full_name=generator.full_name(),
    )


def make_transfer_payload(
    *,
    from_account_id: uuid.UUID | str,
    to_account_id: uuid.UUID | str,
    amount: Decimal | str,
    description: str | None = None,
) -> dict[str, Any]:
    formatted_amount = f"{amount:.2f}" if isinstance(amount, Decimal) else str(amount)
    payload: dict[str, Any] = {
        "from_account_id": str(from_account_id),
        "to_account_id": str(to_account_id),
        "amount": formatted_amount,
    }
    if description is not None:
        payload["description"] = description
    return payload
