import asyncio
from decimal import Decimal

import pytest

from framework.actors import UserFactory
from framework.contracts import ApiErrorContract, TransferContract
from framework.db import LedgerVerifier
from framework.seed import SeededDataGenerator


@pytest.mark.concurrency
async def test_parallel_same_idempotency_key_executes_once(
    ledger_verifier: LedgerVerifier,
    user_factory: UserFactory,
    data_gen: SeededDataGenerator,
) -> None:
    sender, receiver = await user_factory("idem_s"), await user_factory("idem_r")
    src = await sender.open_account("USD", deposit="2000.00")
    dst = await receiver.open_account("USD")

    key = data_gen.idempotency_key("storm")
    body = {"from_account_id": str(src.id), "to_account_id": str(dst.id), "amount": "150.00"}

    responses = await asyncio.gather(
        *(
            sender.api.raw(
                "POST",
                "/api/v1/transfers",
                json_body=body,
                idempotency_key=key,
                allow_retries=False,
            )
            for _ in range(20)
        )
    )

    created = [r for r in responses if r.status_code == 201]
    replayed = [r for r in responses if r.status_code == 200]
    assert len(created) == 1 and len(replayed) == 19
    assert "X-Idempotent-Replayed" not in created[0].headers
    assert all(r.headers.get("X-Idempotent-Replayed") == "true" for r in replayed)

    tx_ids = {TransferContract.model_validate(r.json()).id for r in responses}
    assert len(tx_ids) == 1
    tx_id = next(iter(tx_ids))

    assert (
        await ledger_verifier.count_transfers(initiated_by=sender.user.id, idempotency_key=key) == 1
    )
    assert await ledger_verifier.count_ledger_entries(tx_id) == 2
    assert await ledger_verifier.assert_ledger_invariant(src.id) == Decimal("1850.00")
    assert await ledger_verifier.assert_ledger_invariant(dst.id) == Decimal("150.00")

    # Concurrent mix of valid replays and tampered amount on the same key
    tampered = {**body, "amount": "999.00"}
    mixed = await asyncio.gather(
        *(
            sender.api.raw(
                "POST",
                "/api/v1/transfers",
                json_body=body if i % 2 == 0 else tampered,
                idempotency_key=key,
                allow_retries=False,
            )
            for i in range(10)
        )
    )
    for i, resp in enumerate(mixed):
        if i % 2 == 0:
            assert resp.status_code == 200 and resp.headers.get("X-Idempotent-Replayed") == "true"
        else:
            assert resp.status_code == 409
            assert ApiErrorContract.model_validate(resp.json()).code == "idempotency_key_conflict"

    assert await ledger_verifier.balance(src.id) == Decimal("1850.00")
    assert await ledger_verifier.balance(dst.id) == Decimal("150.00")
