from decimal import Decimal

import pytest

from framework.clients.accounts_client import AccountsClient
from framework.clients.transfers_client import TransfersClient
from framework.factories.payloads import make_transfer_payload
from framework.models.contracts import ApiErrorContract
from framework.utils.seed import SeededDataGenerator
from tests.conftest import AuthenticatedActor, UserActorFactory


@pytest.mark.api
async def test_rbac_isolates_user_resources_from_other_users(
    accounts_client: AccountsClient,
    transfers_client: TransfersClient,
    user_factory: UserActorFactory,
    data_generator: SeededDataGenerator,
) -> None:
    victim = await user_factory("victim")
    attacker = await user_factory("attacker")
    third_party = await user_factory("third")

    victim_acc = await accounts_client.create_account(
        access_token=victim.access_token,
        currency="USD",
    )
    third_acc = await accounts_client.create_account(
        access_token=third_party.access_token,
        currency="USD",
    )
    attacker_acc = await accounts_client.create_account(
        access_token=attacker.access_token,
        currency="USD",
    )
    await accounts_client.deposit(
        access_token=victim.access_token,
        account_id=victim_acc.id,
        amount=Decimal("200.00"),
    )

    legit_tx, _ = await transfers_client.create_transfer(
        access_token=victim.access_token,
        from_account_id=victim_acc.id,
        to_account_id=third_acc.id,
        amount=Decimal("25.00"),
        idempotency_key=data_generator.idempotency_key("legit-rbac"),
    )

    # Attacker (USER) must get 403 on all unauthorized operations
    await accounts_client.get_account_raw(
        access_token=attacker.access_token,
        account_id=victim_acc.id,
        expected_status=403,
    )
    await accounts_client.get_ledger_raw(
        access_token=attacker.access_token,
        account_id=victim_acc.id,
        expected_status=403,
    )
    await accounts_client.list_accounts_raw(
        access_token=attacker.access_token,
        owner_id=victim.user.id,
        expected_status=403,
    )
    await accounts_client.update_status_raw(
        access_token=attacker.access_token,
        account_id=victim_acc.id,
        status="FROZEN",
        expected_status=403,
    )
    await transfers_client.create_transfer_raw(
        access_token=attacker.access_token,
        payload=make_transfer_payload(
            from_account_id=victim_acc.id,
            to_account_id=attacker_acc.id,
            amount="50.00",
        ),
        idempotency_key=data_generator.idempotency_key("steal"),
        expected_status=403,
    )
    await transfers_client.get_transfer_raw(
        access_token=attacker.access_token,
        transfer_id=legit_tx.id,
        expected_status=403,
    )


@pytest.mark.api
async def test_admin_can_inspect_freeze_and_unfreeze_accounts(
    accounts_client: AccountsClient,
    transfers_client: TransfersClient,
    user_factory: UserActorFactory,
    admin_actor: AuthenticatedActor,
    data_generator: SeededDataGenerator,
) -> None:
    customer = await user_factory("freeze_cust")
    acc_1 = await accounts_client.create_account(
        access_token=customer.access_token,
        currency="RUB",
    )
    acc_2 = await accounts_client.create_account(
        access_token=customer.access_token,
        currency="RUB",
    )
    await accounts_client.deposit(
        access_token=customer.access_token,
        account_id=acc_1.id,
        amount=Decimal("400.00"),
    )

    # Admin can filter accounts by owner_id safely under xdist
    customer_accounts = await accounts_client.list_accounts(
        access_token=admin_actor.access_token,
        owner_id=customer.user.id,
    )
    assert {a.id for a in customer_accounts} == {acc_1.id, acc_2.id}

    # Admin freezes acc_1
    frozen = await accounts_client.update_status(
        access_token=admin_actor.access_token,
        account_id=acc_1.id,
        status="FROZEN",
    )
    assert frozen.status == "FROZEN"

    # Deposits and transfers on frozen account must fail with 409 account_frozen
    dep_frozen = await accounts_client.deposit_raw(
        access_token=customer.access_token,
        account_id=acc_1.id,
        amount="50.00",
        expected_status=409,
    )
    assert ApiErrorContract.model_validate(dep_frozen.json()).code == "account_frozen"

    tx_frozen = await transfers_client.create_transfer_raw(
        access_token=customer.access_token,
        payload=make_transfer_payload(
            from_account_id=acc_1.id,
            to_account_id=acc_2.id,
            amount="50.00",
        ),
        idempotency_key=data_generator.idempotency_key("frozen-tx"),
        expected_status=409,
    )
    assert ApiErrorContract.model_validate(tx_frozen.json()).code == "account_frozen"

    # Admin unfreezes acc_1 -> transfers succeed again
    unfrozen = await accounts_client.update_status(
        access_token=admin_actor.access_token,
        account_id=acc_1.id,
        status="ACTIVE",
    )
    assert unfrozen.status == "ACTIVE"

    tx_ok, resp_ok = await transfers_client.create_transfer(
        access_token=customer.access_token,
        from_account_id=acc_1.id,
        to_account_id=acc_2.id,
        amount=Decimal("100.00"),
        idempotency_key=data_generator.idempotency_key("unfrozen-tx"),
    )
    assert resp_ok.status_code == 201
    assert tx_ok.amount == Decimal("100.00")
