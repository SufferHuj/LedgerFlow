"""Independent PostgreSQL checks for API, concurrency and load tests."""

from collections.abc import Sequence
from decimal import Decimal
from uuid import UUID

import allure
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

# A single statement reads balances and entries from the same PostgreSQL snapshot.
ACCOUNT_TOTALS = """
    SELECT a.id, a.balance,
           COALESCE(SUM(e.amount) FILTER (WHERE e.direction = 'CREDIT'), 0) AS credits,
           COALESCE(SUM(e.amount) FILTER (WHERE e.direction = 'DEBIT'), 0) AS debits
    FROM accounts AS a
    LEFT JOIN ledger_entries AS e ON e.account_id = a.id
    GROUP BY a.id, a.balance
"""


class LedgerVerifier:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def balance(self, account_id: UUID) -> Decimal:
        async with self._session_factory() as session:
            result = await session.execute(
                text("SELECT balance FROM accounts WHERE id = :id"), {"id": account_id}
            )
            return Decimal(result.scalar_one())

    async def total_balance(self, account_ids: Sequence[UUID]) -> Decimal:
        async with self._session_factory() as session:
            result = await session.execute(
                text("SELECT COALESCE(SUM(balance), 0.00) FROM accounts WHERE id = ANY(:ids)"),
                {"ids": list(account_ids)},
            )
            return Decimal(result.scalar_one())

    async def count_transfers(self, *, initiated_by: UUID, idempotency_key: str) -> int:
        async with self._session_factory() as session:
            result = await session.execute(
                text("""
                    SELECT COUNT(*) FROM transfers
                    WHERE initiated_by = :user_id AND idempotency_key = :key
                """),
                {"user_id": initiated_by, "key": idempotency_key},
            )
            return int(result.scalar_one())

    async def count_ledger_entries(self, transfer_id: UUID) -> int:
        async with self._session_factory() as session:
            result = await session.execute(
                text("SELECT COUNT(*) FROM ledger_entries WHERE transfer_id = :id"),
                {"id": transfer_id},
            )
            return int(result.scalar_one())

    async def assert_ledger_invariant(self, account_id: UUID) -> Decimal:
        with allure.step(f"Check ledger invariant for {account_id}"):
            async with self._session_factory() as session:
                result = await session.execute(
                    text(f"SELECT * FROM ({ACCOUNT_TOTALS}) AS totals WHERE id = :id"),
                    {"id": account_id},
                )
                row = result.one()
            assert row.balance == row.credits - row.debits, (
                f"Ledger mismatch for {account_id}: balance={row.balance}, "
                f"credits={row.credits}, debits={row.debits}"
            )
            return Decimal(row.balance)
