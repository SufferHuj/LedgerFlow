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
from framework.db import ACCOUNT_TOTALS

_MISMATCH_SQL = text(
    f"""
    SELECT * FROM ({ACCOUNT_TOTALS}) AS totals
    WHERE balance < 0 OR balance <> credits - debits
    """
)

_GLOBAL_TRANSFER_PARITY_SQL = text(
    """
    SELECT
        (SELECT COUNT(*) FROM accounts) AS total_accounts,
        (SELECT COUNT(*) FROM transfers) AS total_transfers,
        COALESCE(SUM(amount) FILTER (WHERE direction = 'DEBIT'), 0) AS transfer_debits,
        COALESCE(SUM(amount) FILTER (WHERE direction = 'CREDIT'), 0) AS transfer_credits
    FROM ledger_entries
    WHERE operation_type = 'TRANSFER'
    """
)


async def verify_global_ledger_integrity() -> None:
    settings = get_test_settings()
    engine = create_async_engine(settings.database_url, isolation_level="REPEATABLE READ")
    try:
        async with engine.connect() as conn:
            mismatches = (await conn.execute(_MISMATCH_SQL)).all()
            if mismatches:
                raise AssertionError(
                    f"Global ledger reconciliation failed on {len(mismatches)} account(s): "
                    f"{mismatches[:5]}"
                )

            stats = (await conn.execute(_GLOBAL_TRANSFER_PARITY_SQL)).one()
            total_accounts = int(stats.total_accounts)
            total_transfers = int(stats.total_transfers)
            debits = Decimal(stats.transfer_debits).quantize(Decimal("0.01"))
            credits = Decimal(stats.transfer_credits).quantize(Decimal("0.01"))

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
