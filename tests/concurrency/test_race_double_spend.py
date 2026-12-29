import asyncio
from decimal import Decimal

import pytest

from framework.actors import UserFactory
from framework.contracts import ApiErrorContract, TransferContract
from framework.db import LedgerVerifier
from framework.seed import SeededDataGenerator


@pytest.mark.concurrency
async def test_parallel_debits_no_overdraft(
    ledger_verifier: LedgerVerifier,
    user_factory: UserFactory,
    data_gen: SeededDataGenerator,
) -> None:
    sender, receiver = await user_factory("race_s"), await user_factory("race_r")
    src = await sender.open_account("RUB", deposit="1000.00")
    dst = await receiver.open_account("RUB")

    body = {"from_account_id": str(src.id), "to_account_id": str(dst.id), "amount": "100.00"}
    responses = await asyncio.gather(
        *(
            sender.api.raw(
                "POST",
                "/api/v1/transfers",
                json_body=body,
                idempotency_key=data_gen.idempotency_key("race"),
                allow_retries=False,
            )
            for _ in range(25)
        )
    )

    ok = [r for r in responses if r.status_code == 201]
    rejected = [r for r in responses if r.status_code == 409]
    assert len(ok) == 10 and len(rejected) == 15

    for r in ok:
        assert TransferContract.model_validate(r.json()).amount == Decimal("100.00")
    for r in rejected:
        assert ApiErrorContract.model_validate(r.json()).code == "insufficient_funds"

    assert await ledger_verifier.assert_ledger_invariant(src.id) == Decimal("0.00")
    assert await ledger_verifier.assert_ledger_invariant(dst.id) == Decimal("1000.00")
    assert await ledger_verifier.total_balance([src.id, dst.id]) == Decimal("1000.00")
