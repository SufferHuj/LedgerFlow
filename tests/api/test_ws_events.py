from decimal import Decimal

import pytest
from websockets.exceptions import ConnectionClosed

from framework.actors import Actor, UserFactory
from framework.contracts import (
    WsDepositEventContract,
    WsStatusEventContract,
    WsSubscribedEventContract,
    WsTransferEventContract,
)
from framework.seed import SeededDataGenerator
from framework.ws import AsyncWSClient


@pytest.mark.api
async def test_ws_delivers_deposit_transfer_and_freeze_events(
    ws_client: AsyncWSClient,
    user_factory: UserFactory,
    admin_actor: Actor,
    data_gen: SeededDataGenerator,
) -> None:
    sender, receiver = await user_factory("ws_s"), await user_factory("ws_r")
    src, dst = await sender.open_account("USD"), await receiver.open_account("USD")

    async with (
        ws_client.connect_account(src.id, access_token=sender.access_token) as s_ws,
        ws_client.connect_account(dst.id, access_token=receiver.access_token) as r_ws,
    ):
        sub_s = WsSubscribedEventContract.model_validate(await s_ws.next_event())
        sub_r = WsSubscribedEventContract.model_validate(await r_ws.next_event())
        assert sub_s.account_id == src.id and sub_s.balance == Decimal("0.00")
        assert sub_r.account_id == dst.id

        await s_ws.send_text("ping")
        assert (await s_ws.wait_for("pong"))["account_id"] == str(src.id)

        await sender.api.deposit(src.id, "300.00")
        dep = WsDepositEventContract.model_validate(await s_ws.wait_for("account.deposited"))
        assert dep.amount == Decimal("300.00") and dep.balance_after == Decimal("300.00")

        tx, _ = await sender.api.transfer(
            src.id,
            dst.id,
            "120.50",
            idempotency_key=data_gen.idempotency_key("ws-tx"),
        )
        debit = WsTransferEventContract.model_validate(await s_ws.wait_for("transfer.debit"))
        credit = WsTransferEventContract.model_validate(await r_ws.wait_for("transfer.credit"))
        assert debit.transfer_id == tx.id and debit.balance_after == Decimal("179.50")
        assert credit.transfer_id == tx.id and credit.balance_after == Decimal("120.50")

        await admin_actor.api.set_account_status(src.id, "FROZEN")
        status_ev = WsStatusEventContract.model_validate(
            await s_ws.wait_for("account.status_changed")
        )
        assert status_ev.status == "FROZEN" and status_ev.balance == Decimal("179.50")


@pytest.mark.api
async def test_ws_auth_rbac_query_token_and_frame_limits(
    ws_client: AsyncWSClient,
    user_factory: UserFactory,
    admin_actor: Actor,
) -> None:
    owner, outsider = await user_factory("ws_owner"), await user_factory("ws_out")
    acc = await owner.open_account("EUR")

    # Missing token, refresh token, outsider USER, and ?token= query param all close with 1008
    for hdr_token, q_token in [
        (None, None),
        (owner.refresh_token, None),
        (outsider.access_token, None),
        (None, owner.access_token),
    ]:
        with pytest.raises(ConnectionClosed) as exc:
            async with ws_client.connect_account(
                acc.id,
                access_token=hdr_token,
                query_token=q_token,
            ) as stream:
                await stream.next_event()
        assert exc.value.rcvd is not None and exc.value.rcvd.code == 1008

    # ADMIN can subscribe to any user's account
    async with ws_client.connect_account(acc.id, access_token=admin_actor.access_token) as adm_ws:
        assert (
            WsSubscribedEventContract.model_validate(await adm_ws.next_event()).account_id == acc.id
        )

    # Oversized text frame (> 1024 chars) closes with 1009 Message Too Big
    with pytest.raises(ConnectionClosed) as big_exc:
        async with ws_client.connect_account(acc.id, access_token=owner.access_token) as own_ws:
            await own_ws.next_event()
            await own_ws.send_text("x" * 2048)
            await own_ws.next_event()
    assert big_exc.value.rcvd is not None and big_exc.value.rcvd.code == 1009
