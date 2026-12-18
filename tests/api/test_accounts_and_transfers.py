import uuid
from decimal import Decimal

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Account, EntryDirection, LedgerEntry, OperationType
from framework.contracts import ApiErrorContract
from framework.seed import SeededDataGenerator
from tests.conftest import UserFactory


@pytest.mark.api
async def test_deposit_idempotency_and_conflict(
    user_factory: UserFactory,
    data_gen: SeededDataGenerator,
) -> None:
    actor = await user_factory("dep_owner")
    rub = await actor.open_account("RUB")
    usd = await actor.open_account("USD")
    assert rub.balance == Decimal("0.00") and usd.currency == "USD"

    key = data_gen.idempotency_key("dep")
    after, resp1 = await actor.api.deposit(rub.id, Decimal("1500.50"), idempotency_key=key)
    assert after.balance == Decimal("1500.50") and "X-Idempotent-Replayed" not in resp1.headers

    replay, resp2 = await actor.api.deposit(rub.id, Decimal("1500.50"), idempotency_key=key)
    assert replay.balance == Decimal("1500.50")
    assert resp2.headers.get("X-Idempotent-Replayed") == "true"

    conflict = await actor.api.raw(
        "POST",
        f"/api/v1/accounts/{rub.id}/deposit",
        json_body={"amount": "9999.00"},
        idempotency_key=key,
        expected_status=409,
    )
    assert ApiErrorContract.model_validate(conflict.json()).code == "idempotency_key_conflict"


@pytest.mark.api
async def test_transfer_replay_and_ledger_entries(
    user_factory: UserFactory,
    data_gen: SeededDataGenerator,
) -> None:
    alice, bob = await user_factory("alice_tx"), await user_factory("bob_tx")
    alice_acc = await alice.open_account("EUR", deposit="500.00")
    bob_acc = await bob.open_account("EUR")

    key = data_gen.idempotency_key("eur-tx")
    tx, r1 = await alice.api.transfer(
        alice_acc.id,
        bob_acc.id,
        Decimal("175.25"),
        idempotency_key=key,
        description="Invoice #42",
    )
    assert r1.status_code == 201 and tx.amount == Decimal("175.25") and tx.currency == "EUR"

    tx_replay, r2 = await alice.api.transfer(
        alice_acc.id,
        bob_acc.id,
        Decimal("175.25"),
        idempotency_key=key,
        description="Invoice #42",
    )
    assert r2.status_code == 200 and r2.headers.get("X-Idempotent-Replayed") == "true"
    assert tx_replay.id == tx.id

    assert (await alice.api.get_account(alice_acc.id)).balance == Decimal("324.75")
    assert (await bob.api.get_account(bob_acc.id)).balance == Decimal("175.25")

    ledger = await alice.api.get_ledger(alice_acc.id)
    assert ledger.total == 2
    assert [e.direction for e in ledger.items] == ["CREDIT", "DEBIT"]
    assert ledger.items[1].transfer_id == tx.id and ledger.items[1].balance_after == Decimal(
        "324.75"
    )
    assert (await bob.api.get_transfer(tx.id)).id == tx.id


@pytest.mark.api
async def test_transfer_validation_rules_and_pagination(
    user_factory: UserFactory,
    data_gen: SeededDataGenerator,
) -> None:
    actor = await user_factory("neg_tx")
    rub1 = await actor.open_account("RUB", deposit="100.00")
    rub2 = await actor.open_account("RUB")
    usd1 = await actor.open_account("USD")

    cases = [
        (rub1.id, rub2.id, "100.01", data_gen.idempotency_key("ins"), 409, "insufficient_funds"),
        (rub1.id, usd1.id, "50.00", data_gen.idempotency_key("fx"), 400, "currency_mismatch"),
        (rub1.id, rub1.id, "10.00", data_gen.idempotency_key("self"), 422, None),
        (rub1.id, rub2.id, "10.00", None, 422, None),
        (
            rub1.id,
            uuid.uuid4(),
            "10.00",
            data_gen.idempotency_key("404"),
            404,
            "destination_account_not_found",
        ),
    ]
    for src, dst, amt, key, status, err_code in cases:
        resp = await actor.api.raw(
            "POST",
            "/api/v1/transfers",
            json_body={"from_account_id": str(src), "to_account_id": str(dst), "amount": amt},
            idempotency_key=key,
            expected_status=status,
        )
        if err_code is not None:
            assert ApiErrorContract.model_validate(resp.json()).code == err_code

    # description=None vs description="" must hash differently under the same Idempotency-Key
    desc_key = data_gen.idempotency_key("desc")
    await actor.api.transfer(rub1.id, rub2.id, "10.00", idempotency_key=desc_key, description=None)
    conflict = await actor.api.raw(
        "POST",
        "/api/v1/transfers",
        json_body={
            "from_account_id": str(rub1.id),
            "to_account_id": str(rub2.id),
            "amount": "10.00",
            "description": "",
        },
        idempotency_key=desc_key,
        expected_status=409,
    )
    assert ApiErrorContract.model_validate(conflict.json()).code == "idempotency_key_conflict"

    assert len(await actor.api.list_accounts(limit=2, offset=1)) == 2

    page = await actor.api.get_ledger(rub1.id, limit=1, offset=1)
    assert page.total == 2 and len(page.items) == 1 and page.items[0].direction == "DEBIT"

    empty = await actor.api.get_ledger(rub1.id, limit=10, offset=50)
    assert empty.total == 2 and empty.items == []


@pytest.mark.api
async def test_balance_cap_returns_409_instead_of_numeric_overflow_500(
    db_session_factory: async_sessionmaker[AsyncSession],
    user_factory: UserFactory,
) -> None:
    actor = await user_factory("overflow")
    acc = await actor.open_account("USD")

    async with db_session_factory() as s:
        cap = Decimal("9999999999995.00")
        await s.execute(update(Account).where(Account.id == acc.id).values(balance=cap))
        s.add(
            LedgerEntry(
                account_id=acc.id,
                operation_type=OperationType.DEPOSIT.value,
                direction=EntryDirection.CREDIT.value,
                amount=cap,
                balance_after=cap,
            )
        )
        await s.commit()

    resp = await actor.api.raw(
        "POST",
        f"/api/v1/accounts/{acc.id}/deposit",
        json_body={"amount": "10.00"},
        expected_status=409,
    )
    assert ApiErrorContract.model_validate(resp.json()).code == "balance_limit_exceeded"
