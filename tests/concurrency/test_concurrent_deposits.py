import asyncio
from decimal import Decimal

import pytest

from framework.clients.accounts_client import AccountsClient
from framework.db.assertions import LedgerVerifier
from framework.utils.seed import SeededDataGenerator
from tests.conftest import UserActorFactory


@pytest.mark.concurrency
async def test_concurrent_deposits_prevent_lost_updates_and_enforce_idempotency(
    accounts_client: AccountsClient,
    ledger_verifier: LedgerVerifier,
    user_factory: UserActorFactory,
    data_generator: SeededDataGenerator,
) -> None:
    """Verifies SELECT ... FOR UPDATE and pg_advisory_xact_lock on concurrent deposits:
    - 20 simultaneous distinct deposits of 50.00 USD yield exact 1000.00 USD (zero lost updates);
    - 15 simultaneous deposits with the same Idempotency-Key credit 75.00 USD exactly once.
    """
    actor = await user_factory("conc_dep")
    account = await accounts_client.create_account(
        access_token=actor.access_token,
        currency="USD",
    )

    distinct_keys = [data_generator.idempotency_key(f"cdep-{i}") for i in range(20)]
    await asyncio.gather(
        *(
            accounts_client.deposit(
                access_token=actor.access_token,
                account_id=account.id,
                amount=Decimal("50.00"),
                idempotency_key=k,
            )
            for k in distinct_keys
        )
    )
    assert await ledger_verifier.assert_account_ledger_invariant(account.id) == Decimal("1000.00")

    shared_dep_key = data_generator.idempotency_key("cdep-same")
    same_key_results = await asyncio.gather(
        *(
            accounts_client.deposit(
                access_token=actor.access_token,
                account_id=account.id,
                amount=Decimal("75.00"),
                idempotency_key=shared_dep_key,
            )
            for _ in range(15)
        )
    )

    replayed_count = sum(
        1 for _, resp in same_key_results if resp.headers.get("X-Idempotent-Replayed") == "true"
    )
    assert replayed_count == 14
    assert await ledger_verifier.assert_account_ledger_invariant(account.id) == Decimal("1075.00")
