"""Post-load PostgreSQL ledger reconciliation utility.

Verifies across the entire `accounts` and `ledger_entries` tables that:
1. zero accounts have a negative balance;
2. every single account satisfies `accounts.balance == SUM(CREDIT) - SUM(DEBIT)`;
3. total transfer `DEBIT` sum equals total transfer `CREDIT` sum globally.
"""

import asyncio
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from framework.config import get_test_settings

_MISMATCH_SQL = text(
    """
    SELECT
        a.id,
        a.balance,
        COALESCE(SUM(CASE WHEN le.direction = 'CREDIT' THEN le.amount ELSE 0 END), 0) AS credits,
        COALESCE(SUM(CASE WHEN le.direction = 'DEBIT' THEN le.amount ELSE 0 END), 0) AS debits
    FROM accounts a
    LEFT JOIN ledger_entries le ON le.account_id = a.id
    GROUP BY a.id, a.balance
    HAVING a.balance < 0
        OR a.balance <> (
            COALESCE(SUM(CASE WHEN le.direction = 'CREDIT' THEN le.amount ELSE 0 END), 0)
            - COALESCE(SUM(CASE WHEN le.direction = 'DEBIT' THEN le.amount ELSE 0 END), 0)
        )
    """
)

_GLOBAL_TRANSFER_PARITY_SQL = text(
    """
    SELECT
        COUNT(DISTINCT a.id) AS total_accounts,
        (SELECT COUNT(*) FROM transfers) AS total_transfers,
        COALESCE(
            SUM(
                CASE
                    WHEN le.operation_type = 'TRANSFER' AND le.direction = 'DEBIT'
                    THEN le.amount ELSE 0
                END
            ),
            0
        ) AS transfer_debits,
        COALESCE(
            SUM(
                CASE
                    WHEN le.operation_type = 'TRANSFER' AND le.direction = 'CREDIT'
                    THEN le.amount ELSE 0
                END
            ),
            0
        ) AS transfer_credits
    FROM accounts a
    LEFT JOIN ledger_entries le ON le.account_id = a.id
    """
)


async def verify_global_ledger_integrity() -> None:
    settings = get_test_settings()
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    try:
        async with engine.connect() as conn:
            mismatches = (await conn.execute(_MISMATCH_SQL)).all()
            if mismatches:
                raise AssertionError(
                    f"Global ledger reconciliation failed on {len(mismatches)} account(s): "
                    f"{mismatches[:5]}"
                )

            stats = (await conn.execute(_GLOBAL_TRANSFER_PARITY_SQL)).one()
            total_accounts = int(stats[0])
            total_transfers = int(stats[1])
            debits = Decimal(stats[2]).quantize(Decimal("0.01"))
            credits = Decimal(stats[3]).quantize(Decimal("0.01"))

            if debits != credits:
                raise AssertionError(
                    f"Double-entry transfer parity broken: debits={debits} != credits={credits}"
                )

            print(
                f"[LedgerFlow Reconcile] OK | accounts={total_accounts}, "
                f"transfers={total_transfers}, transfer_volume={debits} (debits == credits)"
            )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(verify_global_ledger_integrity())
