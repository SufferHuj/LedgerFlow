from decimal import Decimal

import pytest

from framework.clients.accounts_client import AccountsClient
from framework.clients.transfers_client import TransfersClient
from framework.db.assertions import LedgerVerifier
from framework.factories.payloads import make_transfer_payload
from framework.models.contracts import (
    ApiErrorContract,
    WsDepositEventContract,
    WsStatusEventContract,
    WsSubscribedEventContract,
    WsTransferEventContract,
)
from framework.utils.seed import SeededDataGenerator
from framework.ws.client import AsyncWSClient
from tests.conftest import AuthenticatedActor, UserActorFactory


@pytest.mark.e2e
async def test_e2e_multi_party_payment_lifecycle_and_db_reconciliation(
    accounts_client: AccountsClient,
    transfers_client: TransfersClient,
    ws_client: AsyncWSClient,
    ledger_verifier: LedgerVerifier,
    user_factory: UserActorFactory,
    admin_actor: AuthenticatedActor,
    data_generator: SeededDataGenerator,
) -> None:
    """Full end-to-end reconciliation across HTTP API, WebSocket streams, and PostgreSQL ledger."""
    alice = await user_factory("e2e_alice")
    bob = await user_factory("e2e_bob")
    charlie = await user_factory("e2e_charlie")

    alice_acc = await accounts_client.create_account(
        access_token=alice.access_token,
        currency="USD",
    )
    bob_acc = await accounts_client.create_account(
        access_token=bob.access_token,
        currency="USD",
    )
    charlie_acc = await accounts_client.create_account(
        access_token=charlie.access_token,
        currency="USD",
    )
    account_ids = [alice_acc.id, bob_acc.id, charlie_acc.id]

    async with (
        ws_client.connect_account(alice_acc.id, access_token=alice.access_token) as alice_ws,
        ws_client.connect_account(bob_acc.id, access_token=bob.access_token) as bob_ws,
        ws_client.connect_account(charlie_acc.id, access_token=charlie.access_token) as charlie_ws,
    ):
        for stream in (alice_ws, bob_ws, charlie_ws):
            sub = WsSubscribedEventContract.model_validate(await stream.next_event())
            assert sub.balance == Decimal("0.00")

        # Step 1: Initial funding (Alice +1000.00, Bob +250.00 -> total system USD = 1250.00)
        await accounts_client.deposit(
            access_token=alice.access_token,
            account_id=alice_acc.id,
            amount=Decimal("1000.00"),
            idempotency_key=data_generator.idempotency_key("e2e-dep-alice"),
        )
        await accounts_client.deposit(
            access_token=bob.access_token,
            account_id=bob_acc.id,
            amount=Decimal("250.00"),
            idempotency_key=data_generator.idempotency_key("e2e-dep-bob"),
        )

        alice_dep_ws = WsDepositEventContract.model_validate(
            await alice_ws.wait_for_event("account.deposited")
        )
        bob_dep_ws = WsDepositEventContract.model_validate(
            await bob_ws.wait_for_event("account.deposited")
        )
        assert alice_dep_ws.balance_after == Decimal("1000.00")
        assert bob_dep_ws.balance_after == Decimal("250.00")
        assert await ledger_verifier.fetch_total_balance(account_ids) == Decimal("1250.00")

        # Step 2: Multi-hop transfers + idempotent network retry
        key_ab = data_generator.idempotency_key("e2e-a2b")
        tx_ab, resp_ab = await transfers_client.create_transfer(
            access_token=alice.access_token,
            from_account_id=alice_acc.id,
            to_account_id=bob_acc.id,
            amount=Decimal("320.40"),
            idempotency_key=key_ab,
            description="E2E settlement A->B",
        )
        assert resp_ab.status_code == 201

        # Idempotent replay of A->B must return 200 without re-debiting
        tx_ab_replay, resp_ab_replay = await transfers_client.create_transfer(
            access_token=alice.access_token,
            from_account_id=alice_acc.id,
            to_account_id=bob_acc.id,
            amount=Decimal("320.40"),
            idempotency_key=key_ab,
            description="E2E settlement A->B",
        )
        assert resp_ab_replay.status_code == 200
        assert tx_ab_replay.id == tx_ab.id

        # Bob -> Charlie (410.15) and Charlie -> Alice (85.00)
        await transfers_client.create_transfer(
            access_token=bob.access_token,
            from_account_id=bob_acc.id,
            to_account_id=charlie_acc.id,
            amount=Decimal("410.15"),
            idempotency_key=data_generator.idempotency_key("e2e-b2c"),
        )
        await transfers_client.create_transfer(
            access_token=charlie.access_token,
            from_account_id=charlie_acc.id,
            to_account_id=alice_acc.id,
            amount=Decimal("85.00"),
            idempotency_key=data_generator.idempotency_key("e2e-c2a"),
        )

        # Verify WS stream events on Alice (1 debit 320.40, then 1 credit 85.00 -> 764.60)
        alice_debit = WsTransferEventContract.model_validate(
            await alice_ws.wait_for_event("transfer.debit")
        )
        alice_credit = WsTransferEventContract.model_validate(
            await alice_ws.wait_for_event("transfer.credit")
        )
        assert alice_debit.balance_after == Decimal("679.60")
        assert alice_credit.balance_after == Decimal("764.60")

        # Step 3: Admin freezes Bob's account -> operations blocked -> Admin unfreezes
        await accounts_client.update_status(
            access_token=admin_actor.access_token,
            account_id=bob_acc.id,
            status="FROZEN",
        )
        frozen_ev = WsStatusEventContract.model_validate(
            await bob_ws.wait_for_event("account.status_changed")
        )
        assert frozen_ev.status == "FROZEN"
        assert frozen_ev.balance == Decimal("160.25")

        blocked_resp = await transfers_client.create_transfer_raw(
            access_token=bob.access_token,
            payload=make_transfer_payload(
                from_account_id=bob_acc.id,
                to_account_id=charlie_acc.id,
                amount="10.25",
            ),
            idempotency_key=data_generator.idempotency_key("e2e-blocked"),
            expected_status=409,
        )
        assert ApiErrorContract.model_validate(blocked_resp.json()).code == "account_frozen"

        await accounts_client.update_status(
            access_token=admin_actor.access_token,
            account_id=bob_acc.id,
            status="ACTIVE",
        )
        unfrozen_ev = WsStatusEventContract.model_validate(
            await bob_ws.wait_for_event("account.status_changed")
        )
        assert unfrozen_ev.status == "ACTIVE"

        # Bob completes final 10.25 transfer to Charlie
        await transfers_client.create_transfer(
            access_token=bob.access_token,
            from_account_id=bob_acc.id,
            to_account_id=charlie_acc.id,
            amount=Decimal("10.25"),
            idempotency_key=data_generator.idempotency_key("e2e-b2c-final"),
        )
        charlie_credits = await charlie_ws.collect_events(2, event_name="transfer.credit")
        last_charlie_credit = WsTransferEventContract.model_validate(charlie_credits[-1])
        assert last_charlie_credit.balance_after == Decimal("335.40")

    # Step 4: Three-way reconciliation (HTTP API == Ledger Statement == Direct PostgreSQL SQL)
    expected_balances = {
        alice_acc.id: (alice.access_token, Decimal("764.60"), 3),
        bob_acc.id: (bob.access_token, Decimal("150.00"), 4),
        charlie_acc.id: (charlie.access_token, Decimal("335.40"), 3),
    }

    for acc_id, (token, expected_bal, expected_entries) in expected_balances.items():
        api_acc = await accounts_client.get_account(access_token=token, account_id=acc_id)
        api_ledger = await accounts_client.get_ledger(access_token=token, account_id=acc_id)
        db_bal = await ledger_verifier.assert_account_ledger_invariant(acc_id)

        assert api_acc.balance == expected_bal
        assert db_bal == expected_bal
        assert api_ledger.total == expected_entries
        assert api_ledger.items[-1].balance_after == expected_bal

    assert await ledger_verifier.fetch_total_balance(account_ids) == Decimal("1250.00")
