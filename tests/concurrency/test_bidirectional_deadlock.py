import asyncio
from decimal import Decimal

import pytest

from framework.clients.accounts_client import AccountsClient
from framework.clients.transfers_client import TransfersClient
from framework.db.assertions import LedgerVerifier
from framework.utils.seed import SeededDataGenerator
from tests.conftest import UserActorFactory


@pytest.mark.concurrency
async def test_bidirectional_concurrent_transfers_complete_without_deadlock(
    accounts_client: AccountsClient,
    transfers_client: TransfersClient,
    ledger_verifier: LedgerVerifier,
    user_factory: UserActorFactory,
    data_generator: SeededDataGenerator,
) -> None:
    """24 simultaneous opposite transfers (12 Alice->Bob @ 25.00 EUR, 12 Bob->Alice @ 30.00 EUR):
    - verifies deterministic lock ordering (ORDER BY accounts.id ASC FOR UPDATE) prevents deadlocks;
    - all 24 succeed with 201 Created;
    - total balance (2000.00 EUR) and per-account ledger invariants hold exactly.
    """
    alice = await user_factory("deadlock_alice")
    bob = await user_factory("deadlock_bob")

    alice_acc = await accounts_client.create_account(
        access_token=alice.access_token,
        currency="EUR",
    )
    bob_acc = await accounts_client.create_account(
        access_token=bob.access_token,
        currency="EUR",
    )

    await asyncio.gather(
        accounts_client.deposit(
            access_token=alice.access_token,
            account_id=alice_acc.id,
            amount=Decimal("1000.00"),
        ),
        accounts_client.deposit(
            access_token=bob.access_token,
            account_id=bob_acc.id,
            amount=Decimal("1000.00"),
        ),
    )

    coros = []
    for i in range(12):
        coros.append(
            transfers_client.create_transfer(
                access_token=alice.access_token,
                from_account_id=alice_acc.id,
                to_account_id=bob_acc.id,
                amount=Decimal("25.00"),
                idempotency_key=data_generator.idempotency_key(f"a2b-{i}"),
            )
        )
        coros.append(
            transfers_client.create_transfer(
                access_token=bob.access_token,
                from_account_id=bob_acc.id,
                to_account_id=alice_acc.id,
                amount=Decimal("30.00"),
                idempotency_key=data_generator.idempotency_key(f"b2a-{i}"),
            )
        )

    results = await asyncio.gather(*coros)
    assert len(results) == 24
    assert all(resp.status_code == 201 for _, resp in results)

    # Alice: 1000 - 12*25 + 12*30 = 1060.00; Bob: 1000 + 12*25 - 12*30 = 940.00
    alice_final = await ledger_verifier.assert_account_ledger_invariant(alice_acc.id)
    bob_final = await ledger_verifier.assert_account_ledger_invariant(bob_acc.id)
    total_after = await ledger_verifier.fetch_total_balance([alice_acc.id, bob_acc.id])

    assert alice_final == Decimal("1060.00")
    assert bob_final == Decimal("940.00")
    assert total_after == Decimal("2000.00")
