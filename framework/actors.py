from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from decimal import Decimal

from framework.api import LedgerApi
from framework.contracts import AccountContract, CurrencyLiteral, UserContract


@dataclass(frozen=True, slots=True)
class Actor:
    user: UserContract
    password: str = field(repr=False)
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    api: LedgerApi

    async def open_account(
        self,
        currency: CurrencyLiteral = "RUB",
        deposit: Decimal | str | None = None,
    ) -> AccountContract:
        account = await self.api.create_account(currency)
        if deposit is not None:
            account, _ = await self.api.deposit(account.id, deposit)
        return account


UserFactory = Callable[[str], Awaitable[Actor]]
