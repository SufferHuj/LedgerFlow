from decimal import Decimal

import pytest
from websockets.exceptions import ConnectionClosed

from framework.clients.accounts_client import AccountsClient
from framework.clients.transfers_client import TransfersClient
from framework.models.contracts import (
    WsDepositEventContract,
    WsStatusEventContract,
    WsSubscribedEventContract,
    WsTransferEventContract,
)
from framework.utils.seed import SeededDataGenerator
from framework.ws.client import AsyncWSClient
from tests.conftest import AuthenticatedActor, UserActorFactory


@pytest.mark.api
async def test_websocket_delivers_deposit_transfer_and_status_events(
    accounts_client: AccountsClient,
    transfers_client: TransfersClient,
    ws_client: AsyncWSClient,
    user_factory: UserActorFactory,
    admin_actor: AuthenticatedActor,
    data_generator: SeededDataGenerator,
) -> None:
    sender = await user_factory("ws_sender")
    receiver = await user_factory("ws_receiver")

    sender_acc = await accounts_client.create_account(
        access_token=sender.access_token,
        currency="USD",
    )
    receiver_acc = await accounts_client.create_account(
        access_token=receiver.access_token,
        currency="USD",
    )

    async with (
        ws_client.connect_account(
            sender_acc.id,
            access_token=sender.access_token,
        ) as sender_stream,
        ws_client.connect_account(
            receiver_acc.id,
            access_token=receiver.access_token,
        ) as receiver_stream,
    ):
        sub_sender = WsSubscribedEventContract.model_validate(await sender_stream.next_event())
        sub_receiver = WsSubscribedEventContract.model_validate(await receiver_stream.next_event())
        assert sub_sender.account_id == sender_acc.id
        assert sub_sender.balance == Decimal("0.00")
        assert sub_receiver.account_id == receiver_acc.id

        # Verify ping/pong keepalive
        await sender_stream.send_text("ping")
        pong = await sender_stream.wait_for_event("pong")
        assert pong["account_id"] == str(sender_acc.id)

        # Deposit triggers real-time account.deposited event
        await accounts_client.deposit(
            access_token=sender.access_token,
            account_id=sender_acc.id,
            amount=Decimal("300.00"),
        )
        dep_ev = WsDepositEventContract.model_validate(
            await sender_stream.wait_for_event("account.deposited")
        )
        assert dep_ev.amount == Decimal("300.00")
        assert dep_ev.balance_after == Decimal("300.00")

        # Transfer pushes transfer.debit to sender and transfer.credit to receiver
        tx, _ = await transfers_client.create_transfer(
            access_token=sender.access_token,
            from_account_id=sender_acc.id,
            to_account_id=receiver_acc.id,
            amount=Decimal("120.50"),
            idempotency_key=data_generator.idempotency_key("ws-tx"),
        )
        debit_ev = WsTransferEventContract.model_validate(
            await sender_stream.wait_for_event("transfer.debit")
        )
        credit_ev = WsTransferEventContract.model_validate(
            await receiver_stream.wait_for_event("transfer.credit")
        )
        assert debit_ev.transfer_id == tx.id
        assert debit_ev.balance_after == Decimal("179.50")
        assert credit_ev.transfer_id == tx.id
        assert credit_ev.balance_after == Decimal("120.50")

        # Admin freezing sender account pushes account.status_changed
        await accounts_client.update_status(
            access_token=admin_actor.access_token,
            account_id=sender_acc.id,
            status="FROZEN",
        )
        status_ev = WsStatusEventContract.model_validate(
            await sender_stream.wait_for_event("account.status_changed")
        )
        assert status_ev.status == "FROZEN"
        assert status_ev.balance == Decimal("179.50")


@pytest.mark.api
async def test_websocket_enforces_auth_and_rbac_with_policy_violation_1008(
    accounts_client: AccountsClient,
    ws_client: AsyncWSClient,
    user_factory: UserActorFactory,
    admin_actor: AuthenticatedActor,
) -> None:
    owner = await user_factory("ws_owner")
    outsider = await user_factory("ws_outsider")
    account = await accounts_client.create_account(
        access_token=owner.access_token,
        currency="EUR",
    )

    # 1. Missing token -> closed with 1008
    with pytest.raises(ConnectionClosed) as no_tok_exc:
        async with ws_client.connect_account(account.id, access_token=None) as stream:
            await stream.next_event()
    assert no_tok_exc.value.rcvd is not None
    assert no_tok_exc.value.rcvd.code == 1008

    # 2. Refresh token instead of access token -> closed with 1008
    with pytest.raises(ConnectionClosed) as bad_tok_exc:
        async with ws_client.connect_account(
            account.id,
            access_token=owner.refresh_token,
        ) as stream:
            await stream.next_event()
    assert bad_tok_exc.value.rcvd is not None
    assert bad_tok_exc.value.rcvd.code == 1008

    # 3. Outsider USER trying to subscribe to owner's account -> closed with 1008
    with pytest.raises(ConnectionClosed) as rbac_exc:
        async with ws_client.connect_account(
            account.id,
            access_token=outsider.access_token,
        ) as stream:
            await stream.next_event()
    assert rbac_exc.value.rcvd is not None
    assert rbac_exc.value.rcvd.code == 1008

    # 4. ADMIN is permitted to subscribe to any customer's account
    async with ws_client.connect_account(
        account.id,
        access_token=admin_actor.access_token,
    ) as admin_stream:
        sub = WsSubscribedEventContract.model_validate(await admin_stream.next_event())
        assert sub.account_id == account.id

    # 5. Query-string ?token= is explicitly rejected with 1008 to prevent URL credential leaks
    with pytest.raises(ConnectionClosed) as query_tok_exc:
        async with ws_client.connect_account(
            account.id,
            access_token=None,
            query_token=owner.access_token,
        ) as stream:
            await stream.next_event()
    assert query_tok_exc.value.rcvd is not None
    assert query_tok_exc.value.rcvd.code == 1008

    # 6. Oversized incoming text frames (> 1024 chars) are closed with 1009 Message Too Big
    with pytest.raises(ConnectionClosed) as big_frame_exc:
        async with ws_client.connect_account(
            account.id,
            access_token=owner.access_token,
        ) as owner_stream:
            await owner_stream.next_event()
            await owner_stream.send_text("x" * 2048)
            await owner_stream.next_event()
    assert big_frame_exc.value.rcvd is not None
    assert big_frame_exc.value.rcvd.code == 1009
