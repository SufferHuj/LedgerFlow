import asyncio
from decimal import Decimal

import pytest

from framework.clients.accounts_client import AccountsClient
from framework.clients.transfers_client import TransfersClient
from framework.db.assertions import LedgerVerifier
from framework.factories.payloads import make_transfer_payload
from framework.models.contracts import ApiErrorContract, TransferContract
from framework.utils.seed import SeededDataGenerator
from tests.conftest import UserActorFactory


@pytest.mark.concurrency
async def test_concurrent_20_identical_idempotency_keys_execute_exactly_once(
    accounts_client: AccountsClient,
    transfers_client: TransfersClient,
    ledger_verifier: LedgerVerifier,
    user_factory: UserActorFactory,
    data_generator: SeededDataGenerator,
) -> None:
    """20 simultaneous requests with the exact same Idempotency-Key:
    - 1 request creates the transfer (201), 19 receive idempotent replay (200 + header);
    - all 20 return the exact same transfer ID;
    - PostgreSQL contains exactly 1 transfer row and 2 ledger entries;
    - subsequent concurrent mix of matching vs tampered payloads yields 200 vs 409 safely.
    """
    sender = await user_factory("idem_race_sender")
    receiver = await user_factory("idem_race_receiver")

    src_acc = await accounts_client.create_account(
        access_token=sender.access_token,
        currency="USD",
    )
    dst_acc = await accounts_client.create_account(
        access_token=receiver.access_token,
        currency="USD",
    )
    await accounts_client.deposit(
        access_token=sender.access_token,
        account_id=src_acc.id,
        amount=Decimal("2000.00"),
    )

    shared_key = data_generator.idempotency_key("same-storm")
    canonical_payload = make_transfer_payload(
        from_account_id=src_acc.id,
        to_account_id=dst_acc.id,
        amount="150.00",
        description="Idempotent storm payment",
    )

    responses = await asyncio.gather(
        *(
            transfers_client.create_transfer_raw(
                access_token=sender.access_token,
                payload=canonical_payload,
                idempotency_key=shared_key,
                allow_retries=False,
            )
            for _ in range(20)
        )
    )

    created_resps = [r for r in responses if r.status_code == 201]
    replayed_resps = [r for r in responses if r.status_code == 200]

    assert len(created_resps) == 1
    assert len(replayed_resps) == 19
    assert "X-Idempotent-Replayed" not in created_resps[0].headers
    assert all(r.headers.get("X-Idempotent-Replayed") == "true" for r in replayed_resps)

    parsed_transfers = [TransferContract.model_validate(r.json()) for r in responses]
    unique_transfer_ids = {t.id for t in parsed_transfers}
    assert len(unique_transfer_ids) == 1
    single_tx_id = next(iter(unique_transfer_ids))

    assert (
        await ledger_verifier.count_transfers_by_idempotency_key(
            initiated_by=sender.user.id,
            idempotency_key=shared_key,
        )
        == 1
    )
    assert await ledger_verifier.count_ledger_entries_for_transfer(single_tx_id) == 2
    assert await ledger_verifier.assert_account_ledger_invariant(src_acc.id) == Decimal("1850.00")
    assert await ledger_verifier.assert_account_ledger_invariant(dst_acc.id) == Decimal("150.00")

    # Phase 2: concurrent mix of 5 matching replays + 5 tampered-amount requests on the same key
    tampered_payload = make_transfer_payload(
        from_account_id=src_acc.id,
        to_account_id=dst_acc.id,
        amount="999.00",
        description="Idempotent storm payment",
    )
    mixed_tasks = [
        transfers_client.create_transfer_raw(
            access_token=sender.access_token,
            payload=canonical_payload if idx % 2 == 0 else tampered_payload,
            idempotency_key=shared_key,
            allow_retries=False,
        )
        for idx in range(10)
    ]
    mixed_responses = await asyncio.gather(*mixed_tasks)

    for idx, resp in enumerate(mixed_responses):
        if idx % 2 == 0:
            assert resp.status_code == 200
            assert resp.headers.get("X-Idempotent-Replayed") == "true"
        else:
            assert resp.status_code == 409
            assert ApiErrorContract.model_validate(resp.json()).code == "idempotency_key_conflict"

    assert await ledger_verifier.fetch_account_balance(src_acc.id) == Decimal("1850.00")
    assert await ledger_verifier.fetch_account_balance(dst_acc.id) == Decimal("150.00")
