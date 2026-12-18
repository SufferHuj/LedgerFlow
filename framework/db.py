import uuid
from collections.abc import Sequence
from decimal import Decimal

import allure
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Account, EntryDirection, LedgerEntry, Transfer


class LedgerVerifier:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def balance(self, account_id: uuid.UUID) -> Decimal:
        async with self._session_factory() as s:
            val = (
                await s.execute(select(Account.balance).where(Account.id == account_id))
            ).scalar_one()
            return Decimal(val).quantize(Decimal("0.01"))

    async def total_balance(self, account_ids: Sequence[uuid.UUID]) -> Decimal:
        async with self._session_factory() as s:
            val = (
                await s.execute(
                    select(func.coalesce(func.sum(Account.balance), Decimal("0.00"))).where(
                        Account.id.in_(list(account_ids))
                    )
                )
            ).scalar_one()
            return Decimal(val).quantize(Decimal("0.01"))

    async def count_transfers(self, *, initiated_by: uuid.UUID, idempotency_key: str) -> int:
        async with self._session_factory() as s:
            val = (
                await s.execute(
                    select(func.count(Transfer.id)).where(
                        Transfer.initiated_by == initiated_by,
                        Transfer.idempotency_key == idempotency_key,
                    )
                )
            ).scalar_one()
            return int(val)

    async def count_ledger_entries(self, transfer_id: uuid.UUID) -> int:
        async with self._session_factory() as s:
            val = (
                await s.execute(
                    select(func.count(LedgerEntry.id)).where(LedgerEntry.transfer_id == transfer_id)
                )
            ).scalar_one()
            return int(val)

    async def assert_ledger_invariant(self, account_id: uuid.UUID) -> Decimal:
        with allure.step(f"Check ledger invariant for {account_id}"):
            async with self._session_factory() as s:
                await s.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
                bal = (
                    await s.execute(select(Account.balance).where(Account.id == account_id))
                ).scalar_one()
                credits = (
                    await s.execute(
                        select(func.coalesce(func.sum(LedgerEntry.amount), Decimal("0.00"))).where(
                            LedgerEntry.account_id == account_id,
                            LedgerEntry.direction == EntryDirection.CREDIT.value,
                        )
                    )
                ).scalar_one()
                debits = (
                    await s.execute(
                        select(func.coalesce(func.sum(LedgerEntry.amount), Decimal("0.00"))).where(
                            LedgerEntry.account_id == account_id,
                            LedgerEntry.direction == EntryDirection.DEBIT.value,
                        )
                    )
                ).scalar_one()

            actual = Decimal(bal).quantize(Decimal("0.01"))
            expected = (Decimal(credits) - Decimal(debits)).quantize(Decimal("0.01"))
            assert actual == expected, (
                f"Ledger mismatch for {account_id}: balance={actual}, "
                f"credits={credits}, debits={debits}"
            )
            return actual
