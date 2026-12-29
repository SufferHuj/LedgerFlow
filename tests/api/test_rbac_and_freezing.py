from decimal import Decimal

import pytest

from framework.actors import Actor, UserFactory
from framework.contracts import ApiErrorContract
from framework.seed import SeededDataGenerator


@pytest.mark.api
async def test_rbac_blocks_cross_user_access(
    user_factory: UserFactory,
    data_gen: SeededDataGenerator,
) -> None:
    victim = await user_factory("victim")
    attacker = await user_factory("attacker")
    peer = await user_factory("peer")

    victim_acc = await victim.open_account("USD", deposit="200.00")
    peer_acc = await peer.open_account("USD")
    attacker_acc = await attacker.open_account("USD")

    tx, _ = await victim.api.transfer(
        victim_acc.id,
        peer_acc.id,
        "25.00",
        idempotency_key=data_gen.idempotency_key("rbac"),
    )

    await attacker.api.raw("GET", f"/api/v1/accounts/{victim_acc.id}", expected_status=403)
    await attacker.api.raw("GET", f"/api/v1/accounts/{victim_acc.id}/ledger", expected_status=403)
    await attacker.api.raw(
        "GET",
        "/api/v1/accounts",
        params={"owner_id": str(victim.user.id)},
        expected_status=403,
    )
    await attacker.api.raw(
        "PATCH",
        f"/api/v1/accounts/{victim_acc.id}/status",
        json_body={"status": "FROZEN"},
        expected_status=403,
    )
    await attacker.api.raw(
        "POST",
        "/api/v1/transfers",
        json_body={
            "from_account_id": str(victim_acc.id),
            "to_account_id": str(attacker_acc.id),
            "amount": "50.00",
        },
        idempotency_key=data_gen.idempotency_key("steal"),
        expected_status=403,
    )
    await attacker.api.raw("GET", f"/api/v1/transfers/{tx.id}", expected_status=403)


@pytest.mark.api
async def test_admin_freeze_and_unfreeze_lifecycle(
    user_factory: UserFactory,
    admin_actor: Actor,
    data_gen: SeededDataGenerator,
) -> None:
    customer = await user_factory("freeze_cust")
    acc1 = await customer.open_account("RUB", deposit="400.00")
    acc2 = await customer.open_account("RUB")

    listed = await admin_actor.api.list_accounts(owner_id=customer.user.id)
    assert {a.id for a in listed} == {acc1.id, acc2.id}

    assert (await admin_actor.api.set_account_status(acc1.id, "FROZEN")).status == "FROZEN"

    dep_err = await customer.api.raw(
        "POST",
        f"/api/v1/accounts/{acc1.id}/deposit",
        json_body={"amount": "50.00"},
        expected_status=409,
    )
    assert ApiErrorContract.model_validate(dep_err.json()).code == "account_frozen"

    tx_err = await customer.api.raw(
        "POST",
        "/api/v1/transfers",
        json_body={
            "from_account_id": str(acc1.id),
            "to_account_id": str(acc2.id),
            "amount": "50.00",
        },
        idempotency_key=data_gen.idempotency_key("frozen"),
        expected_status=409,
    )
    assert ApiErrorContract.model_validate(tx_err.json()).code == "account_frozen"

    assert (await admin_actor.api.set_account_status(acc1.id, "ACTIVE")).status == "ACTIVE"
    tx_ok, resp = await customer.api.transfer(
        acc1.id,
        acc2.id,
        Decimal("100.00"),
        idempotency_key=data_gen.idempotency_key("unfrozen"),
    )
    assert resp.status_code == 201 and tx_ok.amount == Decimal("100.00")
