import uuid
from decimal import Decimal

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Account, EntryDirection, LedgerEntry, OperationType
from framework.clients.accounts_client import AccountsClient
from framework.clients.transfers_client import TransfersClient
from framework.factories.payloads import make_transfer_payload
from framework.models.contracts import ApiErrorContract
from framework.utils.seed import SeededDataGenerator
from tests.conftest import UserActorFactory


@pytest.mark.api
async def test_multi_currency_accounts_deposit_and_idempotency(
    accounts_client: AccountsClient,
    user_factory: UserActorFactory,
    data_generator: SeededDataGenerator,
) -> None:
    actor = await user_factory("acc_owner")

    rub_acc = await accounts_client.create_account(
        access_token=actor.access_token,
        currency="RUB",
    )
    usd_acc = await accounts_client.create_account(
        access_token=actor.access_token,
        currency="USD",
    )
    assert rub_acc.balance == Decimal("0.00")
    assert usd_acc.currency == "USD"

    idem_key = data_generator.idempotency_key("dep")
    after_dep, resp_first = await accounts_client.deposit(
        access_token=actor.access_token,
        account_id=rub_acc.id,
        amount=Decimal("1500.50"),
        idempotency_key=idem_key,
    )
    assert after_dep.balance == Decimal("1500.50")
    assert "X-Idempotent-Replayed" not in resp_first.headers

    # Replay with identical Idempotency-Key and amount must NOT double-credit
    replayed_dep, resp_replay = await accounts_client.deposit(
        access_token=actor.access_token,
        account_id=rub_acc.id,
        amount=Decimal("1500.50"),
        idempotency_key=idem_key,
    )
    assert replayed_dep.balance == Decimal("1500.50")
    assert resp_replay.headers.get("X-Idempotent-Replayed") == "true"

    # Reusing the same Idempotency-Key with a different deposit amount -> 409 Conflict
    conflict_resp = await accounts_client.deposit_raw(
        access_token=actor.access_token,
        account_id=rub_acc.id,
        amount="9999.00",
        idempotency_key=idem_key,
        expected_status=409,
    )
    assert ApiErrorContract.model_validate(conflict_resp.json()).code == "idempotency_key_conflict"


@pytest.mark.api
async def test_transfer_execution_replay_and_ledger_entries(
    accounts_client: AccountsClient,
    transfers_client: TransfersClient,
    user_factory: UserActorFactory,
    data_generator: SeededDataGenerator,
) -> None:
    alice = await user_factory("alice_tx")
    bob = await user_factory("bob_tx")

    alice_acc = await accounts_client.create_account(
        access_token=alice.access_token,
        currency="EUR",
    )
    bob_acc = await accounts_client.create_account(
        access_token=bob.access_token,
        currency="EUR",
    )
    await accounts_client.deposit(
        access_token=alice.access_token,
        account_id=alice_acc.id,
        amount=Decimal("500.00"),
    )

    tx_key = data_generator.idempotency_key("eur-tx")
    tx, tx_resp = await transfers_client.create_transfer(
        access_token=alice.access_token,
        from_account_id=alice_acc.id,
        to_account_id=bob_acc.id,
        amount=Decimal("175.25"),
        idempotency_key=tx_key,
        description="Invoice #42",
    )
    assert tx_resp.status_code == 201
    assert tx.amount == Decimal("175.25")
    assert tx.currency == "EUR"

    # Replay same transfer Idempotency-Key -> 200 OK with X-Idempotent-Replayed: true
    tx_replay, replay_resp = await transfers_client.create_transfer(
        access_token=alice.access_token,
        from_account_id=alice_acc.id,
        to_account_id=bob_acc.id,
        amount=Decimal("175.25"),
        idempotency_key=tx_key,
        description="Invoice #42",
    )
    assert replay_resp.status_code == 200
    assert replay_resp.headers.get("X-Idempotent-Replayed") == "true"
    assert tx_replay.id == tx.id

    # Verify final balances and double-entry ledger records via API
    alice_updated = await accounts_client.get_account(
        access_token=alice.access_token,
        account_id=alice_acc.id,
    )
    bob_updated = await accounts_client.get_account(
        access_token=bob.access_token,
        account_id=bob_acc.id,
    )
    assert alice_updated.balance == Decimal("324.75")
    assert bob_updated.balance == Decimal("175.25")

    alice_ledger = await accounts_client.get_ledger(
        access_token=alice.access_token,
        account_id=alice_acc.id,
    )
    assert alice_ledger.total == 2
    assert [item.direction for item in alice_ledger.items] == ["CREDIT", "DEBIT"]
    assert alice_ledger.items[1].transfer_id == tx.id
    assert alice_ledger.items[1].balance_after == Decimal("324.75")

    bob_view_tx = await transfers_client.get_transfer(
        access_token=bob.access_token,
        transfer_id=tx.id,
    )
    assert bob_view_tx.id == tx.id


@pytest.mark.api
async def test_transfer_negative_business_and_validation_rules(
    accounts_client: AccountsClient,
    transfers_client: TransfersClient,
    user_factory: UserActorFactory,
    data_generator: SeededDataGenerator,
) -> None:
    actor = await user_factory("neg_tx")
    rub_1 = await accounts_client.create_account(access_token=actor.access_token, currency="RUB")
    rub_2 = await accounts_client.create_account(access_token=actor.access_token, currency="RUB")
    usd_1 = await accounts_client.create_account(access_token=actor.access_token, currency="USD")

    await accounts_client.deposit(
        access_token=actor.access_token,
        account_id=rub_1.id,
        amount=Decimal("100.00"),
    )

    # 1. Insufficient funds -> 409
    insuff_resp = await transfers_client.create_transfer_raw(
        access_token=actor.access_token,
        payload=make_transfer_payload(
            from_account_id=rub_1.id,
            to_account_id=rub_2.id,
            amount="100.01",
        ),
        idempotency_key=data_generator.idempotency_key("insuff"),
        expected_status=409,
    )
    assert ApiErrorContract.model_validate(insuff_resp.json()).code == "insufficient_funds"

    # 2. Cross-currency RUB -> USD -> 400
    mismatch_resp = await transfers_client.create_transfer_raw(
        access_token=actor.access_token,
        payload=make_transfer_payload(
            from_account_id=rub_1.id,
            to_account_id=usd_1.id,
            amount="50.00",
        ),
        idempotency_key=data_generator.idempotency_key("fx"),
        expected_status=400,
    )
    assert ApiErrorContract.model_validate(mismatch_resp.json()).code == "currency_mismatch"

    # 3. Self-transfer -> 422
    await transfers_client.create_transfer_raw(
        access_token=actor.access_token,
        payload=make_transfer_payload(
            from_account_id=rub_1.id,
            to_account_id=rub_1.id,
            amount="10.00",
        ),
        idempotency_key=data_generator.idempotency_key("self"),
        expected_status=422,
    )

    # 4. Missing Idempotency-Key header -> 422
    await transfers_client.create_transfer_raw(
        access_token=actor.access_token,
        payload=make_transfer_payload(
            from_account_id=rub_1.id,
            to_account_id=rub_2.id,
            amount="10.00",
        ),
        idempotency_key=None,
        expected_status=422,
    )

    # 5. Non-existent destination account -> 404
    missing_resp = await transfers_client.create_transfer_raw(
        access_token=actor.access_token,
        payload=make_transfer_payload(
            from_account_id=rub_1.id,
            to_account_id=uuid.uuid4(),
            amount="10.00",
        ),
        idempotency_key=data_generator.idempotency_key("missing"),
        expected_status=404,
    )
    assert (
        ApiErrorContract.model_validate(missing_resp.json()).code == "destination_account_not_found"
    )

    # 6. Idempotency hash distinguishes description=None vs description=""
    desc_key = data_generator.idempotency_key("desc-null-vs-empty")
    await transfers_client.create_transfer(
        access_token=actor.access_token,
        from_account_id=rub_1.id,
        to_account_id=rub_2.id,
        amount=Decimal("10.00"),
        idempotency_key=desc_key,
        description=None,
    )
    empty_desc_conflict = await transfers_client.create_transfer_raw(
        access_token=actor.access_token,
        payload=make_transfer_payload(
            from_account_id=rub_1.id,
            to_account_id=rub_2.id,
            amount="10.00",
            description="",
        ),
        idempotency_key=desc_key,
        expected_status=409,
    )
    assert (
        ApiErrorContract.model_validate(empty_desc_conflict.json()).code
        == "idempotency_key_conflict"
    )

    # 7. Pagination boundaries for accounts and ledger
    paged_accounts = await accounts_client.list_accounts(
        access_token=actor.access_token,
        limit=2,
        offset=1,
    )
    assert len(paged_accounts) == 2

    page_slice = await accounts_client.get_ledger(
        access_token=actor.access_token,
        account_id=rub_1.id,
        limit=1,
        offset=1,
    )
    assert page_slice.total == 2
    assert len(page_slice.items) == 1
    assert page_slice.items[0].direction == "DEBIT"

    empty_page = await accounts_client.get_ledger(
        access_token=actor.access_token,
        account_id=rub_1.id,
        limit=10,
        offset=50,
    )
    assert empty_page.total == 2
    assert empty_page.items == []


@pytest.mark.api
async def test_balance_upper_bound_prevents_numeric_overflow_500(
    accounts_client: AccountsClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    user_factory: UserActorFactory,
) -> None:
    actor = await user_factory("overflow_guard")
    acc = await accounts_client.create_account(access_token=actor.access_token, currency="USD")

    async with db_session_factory() as session:
        seed_cap = Decimal("9999999999995.00")
        await session.execute(update(Account).where(Account.id == acc.id).values(balance=seed_cap))
        session.add(
            LedgerEntry(
                account_id=acc.id,
                transfer_id=None,
                operation_type=OperationType.DEPOSIT.value,
                direction=EntryDirection.CREDIT.value,
                amount=seed_cap,
                balance_after=seed_cap,
            )
        )
        await session.commit()

    overflow_resp = await accounts_client.deposit_raw(
        access_token=actor.access_token,
        account_id=acc.id,
        amount="10.00",
        expected_status=409,
    )
    assert ApiErrorContract.model_validate(overflow_resp.json()).code == "balance_limit_exceeded"
