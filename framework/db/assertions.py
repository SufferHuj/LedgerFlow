import uuid
from collections.abc import Sequence
from decimal import Decimal

import allure
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Account, EntryDirection, LedgerEntry, Transfer


class LedgerVerifier:
    """Direct PostgreSQL inspector for verifying financial & double-entry ledger invariants."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def fetch_account_balance(self, account_id: uuid.UUID) -> Decimal:
        async with self._session_factory() as session:
            balance = (
                await session.execute(select(Account.balance).where(Account.id == account_id))
            ).scalar_one()
            return Decimal(balance).quantize(Decimal("0.01"))

    async def fetch_total_balance(self, account_ids: Sequence[uuid.UUID]) -> Decimal:
        async with self._session_factory() as session:
            total = (
                await session.execute(
                    select(func.coalesce(func.sum(Account.balance), Decimal("0.00"))).where(
                        Account.id.in_(list(account_ids))
                    )
                )
            ).scalar_one()
            return Decimal(total).quantize(Decimal("0.01"))

    async def count_transfers_by_idempotency_key(
        self,
        *,
        initiated_by: uuid.UUID,
        idempotency_key: str,
    ) -> int:
        async with self._session_factory() as session:
            count = (
                await session.execute(
                    select(func.count(Transfer.id)).where(
                        Transfer.initiated_by == initiated_by,
                        Transfer.idempotency_key == idempotency_key,
                    )
                )
            ).scalar_one()
            return int(count)

    async def count_ledger_entries_for_transfer(self, transfer_id: uuid.UUID) -> int:
        async with self._session_factory() as session:
            count = (
                await session.execute(
                    select(func.count(LedgerEntry.id)).where(LedgerEntry.transfer_id == transfer_id)
                )
            ).scalar_one()
            return int(count)

    async def assert_account_ledger_invariant(self, account_id: uuid.UUID) -> Decimal:
        with allure.step(f"Verify ledger invariant (balance == credits - debits) for {account_id}"):
            async with self._session_factory() as session:
                await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
                balance = (
                    await session.execute(select(Account.balance).where(Account.id == account_id))
                ).scalar_one()

                credits = (
                    await session.execute(
                        select(func.coalesce(func.sum(LedgerEntry.amount), Decimal("0.00"))).where(
                            LedgerEntry.account_id == account_id,
                            LedgerEntry.direction == EntryDirection.CREDIT.value,
                        )
                    )
                ).scalar_one()

                debits = (
                    await session.execute(
                        select(func.coalesce(func.sum(LedgerEntry.amount), Decimal("0.00"))).where(
                            LedgerEntry.account_id == account_id,
                            LedgerEntry.direction == EntryDirection.DEBIT.value,
                        )
                    )
                ).scalar_one()

            quantized_balance = Decimal(balance).quantize(Decimal("0.01"))
            expected_balance = (Decimal(credits) - Decimal(debits)).quantize(Decimal("0.01"))
            assert quantized_balance == expected_balance, (
                f"Ledger invariant violated for account {account_id}: "
                f"accounts.balance={quantized_balance}, credits={credits}, debits={debits}, "
                f"expected={expected_balance}"
            )
            return quantized_balance
