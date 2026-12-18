import asyncio
from decimal import Decimal

import pytest

from framework.clients.accounts_client import AccountsClient
from framework.clients.transfers_client import TransfersClient
from framework.db.assertions import LedgerVerifier
from framework.models.contracts import WsSubscribedEventContract, WsTransferEventContract
from framework.utils.seed import SeededDataGenerator
from framework.ws.client import AsyncWSClient
from tests.conftest import UserActorFactory


@pytest.mark.concurrency
async def test_websocket_receives_all_events_under_concurrent_transfer_burst(
    accounts_client: AccountsClient,
    transfers_client: TransfersClient,
    ws_client: AsyncWSClient,
    ledger_verifier: LedgerVerifier,
    user_factory: UserActorFactory,
    data_generator: SeededDataGenerator,
) -> None:
    """15 concurrent incoming transfers while an active WebSocket subscriber is listening:
    - every committed transfer delivers its corresponding transfer.credit event without loss;
    - event transfer IDs match HTTP responses 1-to-1;
    - maximum balance_after in stream equals final PostgreSQL balance (150.00 RUB).
    """
    sender = await user_factory("ws_burst_sender")
    receiver = await user_factory("ws_burst_receiver")

    sender_acc = await accounts_client.create_account(
        access_token=sender.access_token,
        currency="RUB",
    )
    receiver_acc = await accounts_client.create_account(
        access_token=receiver.access_token,
        currency="RUB",
    )
    await accounts_client.deposit(
        access_token=sender.access_token,
        account_id=sender_acc.id,
        amount=Decimal("500.00"),
    )

    burst_size = 15
    async with ws_client.connect_account(
        receiver_acc.id,
        access_token=receiver.access_token,
    ) as stream:
        initial = WsSubscribedEventContract.model_validate(await stream.next_event())
        assert initial.balance == Decimal("0.00")

        transfer_tasks = [
            transfers_client.create_transfer(
                access_token=sender.access_token,
                from_account_id=sender_acc.id,
                to_account_id=receiver_acc.id,
                amount=Decimal("10.00"),
                idempotency_key=data_generator.idempotency_key(f"wsburst-{idx}"),
            )
            for idx in range(burst_size)
        ]

        tx_results, raw_ws_events = await asyncio.gather(
            asyncio.gather(*transfer_tasks),
            stream.collect_events(burst_size, event_name="transfer.credit", wait_seconds=10.0),
        )

    http_tx_ids = {tx.id for tx, resp in tx_results if resp.status_code == 201}
    ws_events = [WsTransferEventContract.model_validate(ev) for ev in raw_ws_events]
    ws_tx_ids = {ev.transfer_id for ev in ws_events}

    assert len(http_tx_ids) == burst_size
    assert ws_tx_ids == http_tx_ids
    assert max(ev.balance_after for ev in ws_events) == Decimal("150.00")
    assert await ledger_verifier.assert_account_ledger_invariant(receiver_acc.id) == Decimal(
        "150.00"
    )
    assert await ledger_verifier.assert_account_ledger_invariant(sender_acc.id) == Decimal("350.00")
