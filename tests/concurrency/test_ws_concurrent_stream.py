import asyncio
from decimal import Decimal

import pytest

from framework.actors import UserFactory
from framework.contracts import WsSubscribedEventContract, WsTransferEventContract
from framework.db import LedgerVerifier
from framework.seed import SeededDataGenerator
from framework.ws import AsyncWSClient


@pytest.mark.concurrency
async def test_ws_receives_all_events_during_transfer_burst(
    ws_client: AsyncWSClient,
    ledger_verifier: LedgerVerifier,
    user_factory: UserFactory,
    data_gen: SeededDataGenerator,
) -> None:
    sender, receiver = await user_factory("wsb_s"), await user_factory("wsb_r")
    src = await sender.open_account("RUB", deposit="500.00")
    dst = await receiver.open_account("RUB")

    burst = 15
    async with ws_client.connect_account(dst.id, access_token=receiver.access_token) as stream:
        assert WsSubscribedEventContract.model_validate(
            await stream.next_event()
        ).balance == Decimal("0.00")

        tx_results, raw_events = await asyncio.gather(
            asyncio.gather(
                *(
                    sender.api.transfer(
                        src.id,
                        dst.id,
                        "10.00",
                        idempotency_key=data_gen.idempotency_key(f"wsb-{i}"),
                    )
                    for i in range(burst)
                )
            ),
            stream.collect(burst, event_name="transfer.credit", wait_seconds=10.0),
        )

    http_ids = {tx.id for tx, resp in tx_results if resp.status_code == 201}
    ws_events = [WsTransferEventContract.model_validate(ev) for ev in raw_events]
    assert len(http_ids) == burst and {ev.transfer_id for ev in ws_events} == http_ids
    assert max(ev.balance_after for ev in ws_events) == Decimal("150.00")
    assert await ledger_verifier.assert_ledger_invariant(dst.id) == Decimal("150.00")
    assert await ledger_verifier.assert_ledger_invariant(src.id) == Decimal("350.00")
