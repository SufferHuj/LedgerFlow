import asyncio
from decimal import Decimal

import pytest

from framework.actors import UserFactory
from framework.db import LedgerVerifier
from framework.seed import SeededDataGenerator


@pytest.mark.concurrency
async def test_bidirectional_transfers_no_deadlock(
    ledger_verifier: LedgerVerifier,
    user_factory: UserFactory,
    data_gen: SeededDataGenerator,
) -> None:
    alice, bob = await user_factory("dl_alice"), await user_factory("dl_bob")
    a_acc, b_acc = await asyncio.gather(
        alice.open_account("EUR", deposit="1000.00"),
        bob.open_account("EUR", deposit="1000.00"),
    )

    tasks = []
    for i in range(12):
        tasks.append(
            alice.api.transfer(
                a_acc.id, b_acc.id, "25.00", idempotency_key=data_gen.idempotency_key(f"ab-{i}")
            )
        )
        tasks.append(
            bob.api.transfer(
                b_acc.id, a_acc.id, "30.00", idempotency_key=data_gen.idempotency_key(f"ba-{i}")
            )
        )

    results = await asyncio.gather(*tasks)
    assert len(results) == 24 and all(resp.status_code == 201 for _, resp in results)

    assert await ledger_verifier.assert_ledger_invariant(a_acc.id) == Decimal("1060.00")
    assert await ledger_verifier.assert_ledger_invariant(b_acc.id) == Decimal("940.00")
    assert await ledger_verifier.total_balance([a_acc.id, b_acc.id]) == Decimal("2000.00")
