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
async def test_concurrent_25_debits_prevent_overdraft_and_preserve_total_money(
    accounts_client: AccountsClient,
    transfers_client: TransfersClient,
    ledger_verifier: LedgerVerifier,
    user_factory: UserActorFactory,
    data_generator: SeededDataGenerator,
) -> None:
    """25 concurrent 100.00 RUB transfers against a 1000.00 RUB balance:
    - exactly 10 succeed (201) and 15 fail (409 insufficient_funds);
    - zero 5xx errors;
    - source balance ends at 0.00 (never negative) and total system money stays 1000.00.
    """
    sender = await user_factory("race_sender")
    receiver = await user_factory("race_receiver")

    src_acc = await accounts_client.create_account(
        access_token=sender.access_token,
        currency="RUB",
    )
    dst_acc = await accounts_client.create_account(
        access_token=receiver.access_token,
        currency="RUB",
    )
    await accounts_client.deposit(
        access_token=sender.access_token,
        account_id=src_acc.id,
        amount=Decimal("1000.00"),
    )

    total_before = await ledger_verifier.fetch_total_balance([src_acc.id, dst_acc.id])
    assert total_before == Decimal("1000.00")

    payload = make_transfer_payload(
        from_account_id=src_acc.id,
        to_account_id=dst_acc.id,
        amount="100.00",
        description="Concurrent debit race",
    )
    idem_keys = [data_generator.idempotency_key("race") for _ in range(25)]

    responses = await asyncio.gather(
        *(
            transfers_client.create_transfer_raw(
                access_token=sender.access_token,
                payload=payload,
                idempotency_key=key,
                allow_retries=False,
            )
            for key in idem_keys
        )
    )

    succeeded = [r for r in responses if r.status_code == 201]
    rejected = [r for r in responses if r.status_code == 409]

    assert len(succeeded) == 10, f"Expected 10 successful transfers, got {len(succeeded)}"
    assert len(rejected) == 15, f"Expected 15 rejected transfers, got {len(rejected)}"

    for ok_resp in succeeded:
        tx = TransferContract.model_validate(ok_resp.json())
        assert tx.amount == Decimal("100.00")

    for err_resp in rejected:
        err = ApiErrorContract.model_validate(err_resp.json())
        assert err.code == "insufficient_funds"

    src_balance_db = await ledger_verifier.assert_account_ledger_invariant(src_acc.id)
    dst_balance_db = await ledger_verifier.assert_account_ledger_invariant(dst_acc.id)
    total_after = await ledger_verifier.fetch_total_balance([src_acc.id, dst_acc.id])

    assert src_balance_db == Decimal("0.00")
    assert dst_balance_db == Decimal("1000.00")
    assert total_after == total_before
