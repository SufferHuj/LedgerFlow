from decimal import Decimal

import pytest

from framework.actors import Actor, UserFactory
from framework.contracts import (
    ApiErrorContract,
    WsDepositEventContract,
    WsStatusEventContract,
    WsSubscribedEventContract,
    WsTransferEventContract,
)
from framework.db import LedgerVerifier
from framework.seed import SeededDataGenerator
from framework.ws import AsyncWSClient


@pytest.mark.e2e
async def test_payment_lifecycle_reconciliation(
    ws_client: AsyncWSClient,
    ledger_verifier: LedgerVerifier,
    user_factory: UserFactory,
    admin_actor: Actor,
    data_gen: SeededDataGenerator,
) -> None:
    alice, bob, charlie = (
        await user_factory("e2e_a"),
        await user_factory("e2e_b"),
        await user_factory("e2e_c"),
    )
    a_acc = await alice.open_account("USD")
    b_acc = await bob.open_account("USD")
    c_acc = await charlie.open_account("USD")
    ids = [a_acc.id, b_acc.id, c_acc.id]

    async with (
        ws_client.connect_account(a_acc.id, access_token=alice.access_token) as a_ws,
        ws_client.connect_account(b_acc.id, access_token=bob.access_token) as b_ws,
        ws_client.connect_account(c_acc.id, access_token=charlie.access_token) as c_ws,
    ):
        for s in (a_ws, b_ws, c_ws):
            assert WsSubscribedEventContract.model_validate(
                await s.next_event()
            ).balance == Decimal("0.00")

        await alice.api.deposit(
            a_acc.id, "1000.00", idempotency_key=data_gen.idempotency_key("dep-a")
        )
        await bob.api.deposit(b_acc.id, "250.00", idempotency_key=data_gen.idempotency_key("dep-b"))
        assert WsDepositEventContract.model_validate(
            await a_ws.wait_for("account.deposited")
        ).balance_after == Decimal("1000.00")
        assert WsDepositEventContract.model_validate(
            await b_ws.wait_for("account.deposited")
        ).balance_after == Decimal("250.00")
        assert await ledger_verifier.total_balance(ids) == Decimal("1250.00")

        k_ab = data_gen.idempotency_key("a2b")
        tx_ab, r1 = await alice.api.transfer(a_acc.id, b_acc.id, "320.40", idempotency_key=k_ab)
        tx_ab_dup, r2 = await alice.api.transfer(a_acc.id, b_acc.id, "320.40", idempotency_key=k_ab)
        assert r1.status_code == 201 and r2.status_code == 200 and tx_ab_dup.id == tx_ab.id

        await bob.api.transfer(
            b_acc.id, c_acc.id, "410.15", idempotency_key=data_gen.idempotency_key("b2c")
        )
        await charlie.api.transfer(
            c_acc.id, a_acc.id, "85.00", idempotency_key=data_gen.idempotency_key("c2a")
        )

        assert WsTransferEventContract.model_validate(
            await a_ws.wait_for("transfer.debit")
        ).balance_after == Decimal("679.60")
        assert WsTransferEventContract.model_validate(
            await a_ws.wait_for("transfer.credit")
        ).balance_after == Decimal("764.60")

        await admin_actor.api.set_account_status(b_acc.id, "FROZEN")
        frz = WsStatusEventContract.model_validate(await b_ws.wait_for("account.status_changed"))
        assert frz.status == "FROZEN" and frz.balance == Decimal("160.25")

        blocked = await bob.api.raw(
            "POST",
            "/api/v1/transfers",
            json_body={
                "from_account_id": str(b_acc.id),
                "to_account_id": str(c_acc.id),
                "amount": "10.25",
            },
            idempotency_key=data_gen.idempotency_key("blocked"),
            expected_status=409,
        )
        assert ApiErrorContract.model_validate(blocked.json()).code == "account_frozen"

        await admin_actor.api.set_account_status(b_acc.id, "ACTIVE")
        assert (
            WsStatusEventContract.model_validate(
                await b_ws.wait_for("account.status_changed")
            ).status
            == "ACTIVE"
        )

        await bob.api.transfer(
            b_acc.id, c_acc.id, "10.25", idempotency_key=data_gen.idempotency_key("b2c2")
        )
        c_credits = await c_ws.collect(2, event_name="transfer.credit")
        assert WsTransferEventContract.model_validate(c_credits[-1]).balance_after == Decimal(
            "335.40"
        )

    for actor, acc_id, expected_bal, expected_entries in [
        (alice, a_acc.id, Decimal("764.60"), 3),
        (bob, b_acc.id, Decimal("150.00"), 4),
        (charlie, c_acc.id, Decimal("335.40"), 3),
    ]:
        api_acc = await actor.api.get_account(acc_id)
        ledger = await actor.api.get_ledger(acc_id)
        db_bal = await ledger_verifier.assert_ledger_invariant(acc_id)
        assert api_acc.balance == db_bal == expected_bal
        assert ledger.total == expected_entries and ledger.items[-1].balance_after == expected_bal

    assert await ledger_verifier.total_balance(ids) == Decimal("1250.00")
