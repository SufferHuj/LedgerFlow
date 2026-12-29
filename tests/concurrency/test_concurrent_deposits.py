import asyncio
from decimal import Decimal

import pytest

from framework.actors import UserFactory
from framework.db import LedgerVerifier
from framework.seed import SeededDataGenerator


@pytest.mark.concurrency
async def test_parallel_deposits_no_lost_updates_and_idempotent(
    ledger_verifier: LedgerVerifier,
    user_factory: UserFactory,
    data_gen: SeededDataGenerator,
) -> None:
    actor = await user_factory("cdep")
    acc = await actor.open_account("USD")

    await asyncio.gather(
        *(
            actor.api.deposit(acc.id, "50.00", idempotency_key=data_gen.idempotency_key(f"d-{i}"))
            for i in range(20)
        )
    )
    assert await ledger_verifier.assert_ledger_invariant(acc.id) == Decimal("1000.00")

    shared = data_gen.idempotency_key("d-same")
    same_res = await asyncio.gather(
        *(actor.api.deposit(acc.id, "75.00", idempotency_key=shared) for _ in range(15))
    )
    assert sum(1 for _, r in same_res if r.headers.get("X-Idempotent-Replayed") == "true") == 14
    assert await ledger_verifier.assert_ledger_invariant(acc.id) == Decimal("1075.00")
