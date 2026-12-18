from decimal import Decimal

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import (
    Account,
    AccountStatus,
    Currency,
    EntryDirection,
    IdempotencyRecord,
    LedgerEntry,
    OperationType,
    Transfer,
    User,
    UserRole,
)
from framework.db.assertions import LedgerVerifier
from framework.utils.seed import SeededDataGenerator


async def _create_test_user(
    session: AsyncSession,
    generator: SeededDataGenerator,
    *,
    prefix: str = "dbuser",
) -> User:
    user = User(
        email=generator.unique_email(prefix=prefix),
        password_hash="$2b$04$placeholderhashforasyncdbtests00000000000000000000000",
        full_name=generator.full_name(),
        role=UserRole.USER.value,
        is_active=True,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


@pytest.mark.db
async def test_db_crud_user_account_and_ledger_invariant(
    db_session: AsyncSession,
    data_generator: SeededDataGenerator,
    ledger_verifier: LedgerVerifier,
) -> None:
    user = await _create_test_user(db_session, data_generator, prefix="crud")
    account = Account(
        owner_id=user.id,
        currency=Currency.USD.value,
        balance=Decimal("250.75"),
        status=AccountStatus.ACTIVE.value,
    )
    db_session.add(account)
    await db_session.flush()

    entry = LedgerEntry(
        account_id=account.id,
        transfer_id=None,
        operation_type=OperationType.DEPOSIT.value,
        direction=EntryDirection.CREDIT.value,
        amount=Decimal("250.75"),
        balance_after=Decimal("250.75"),
    )
    db_session.add(entry)
    await db_session.commit()

    fetched = (
        await db_session.execute(select(Account).where(Account.id == account.id))
    ).scalar_one()
    assert fetched.balance == Decimal("250.75")
    assert isinstance(fetched.balance, Decimal)

    verified_balance = await ledger_verifier.assert_account_ledger_invariant(account.id)
    assert verified_balance == Decimal("250.75")


@pytest.mark.db
async def test_db_unique_user_email_constraint(
    db_session: AsyncSession,
    data_generator: SeededDataGenerator,
) -> None:
    user = await _create_test_user(db_session, data_generator, prefix="dup")
    duplicate = User(
        email=user.email,
        password_hash=user.password_hash,
        full_name="Duplicate Email User",
        role=UserRole.USER.value,
    )
    db_session.add(duplicate)

    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


@pytest.mark.db
async def test_db_unique_idempotency_triplet_constraint(
    db_session: AsyncSession,
    data_generator: SeededDataGenerator,
) -> None:
    user_a = await _create_test_user(db_session, data_generator, prefix="idem_a")
    user_b = await _create_test_user(db_session, data_generator, prefix="idem_b")
    shared_key = data_generator.idempotency_key("db-idem")

    rec_1 = IdempotencyRecord(
        user_id=user_a.id,
        endpoint="POST:/api/v1/transfers",
        idempotency_key=shared_key,
        request_hash="a" * 64,
        status_code=201,
        response_body={"id": "tx-1"},
    )
    # Same key for a DIFFERENT user must succeed
    rec_other_user = IdempotencyRecord(
        user_id=user_b.id,
        endpoint="POST:/api/v1/transfers",
        idempotency_key=shared_key,
        request_hash="b" * 64,
        status_code=201,
        response_body={"id": "tx-2"},
    )
    db_session.add_all([rec_1, rec_other_user])
    await db_session.commit()

    # Exact duplicate (user_id, endpoint, idempotency_key) must fail
    rec_dup = IdempotencyRecord(
        user_id=user_a.id,
        endpoint="POST:/api/v1/transfers",
        idempotency_key=shared_key,
        request_hash="a" * 64,
        status_code=201,
        response_body={"id": "tx-1"},
    )
    db_session.add(rec_dup)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


@pytest.mark.db
async def test_db_check_account_negative_balance_rejected(
    db_session: AsyncSession,
    data_generator: SeededDataGenerator,
) -> None:
    user = await _create_test_user(db_session, data_generator, prefix="negbal")
    overdrawn_account = Account(
        owner_id=user.id,
        currency=Currency.RUB.value,
        balance=Decimal("-0.01"),
        status=AccountStatus.ACTIVE.value,
    )
    db_session.add(overdrawn_account)

    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


@pytest.mark.db
async def test_db_check_transfer_positive_amount_and_distinct_accounts(
    db_session: AsyncSession,
    data_generator: SeededDataGenerator,
) -> None:
    user = await _create_test_user(db_session, data_generator, prefix="txcheck")
    user_id = user.id
    acc_1 = Account(owner_id=user_id, currency=Currency.EUR.value, balance=Decimal("500.00"))
    acc_2 = Account(owner_id=user_id, currency=Currency.EUR.value, balance=Decimal("100.00"))
    db_session.add_all([acc_1, acc_2])
    await db_session.commit()
    acc_1_id, acc_2_id = acc_1.id, acc_2.id

    # Self-transfer must be rejected by ck_transfers_distinct_accounts
    self_tx = Transfer(
        from_account_id=acc_1_id,
        to_account_id=acc_1_id,
        amount=Decimal("10.00"),
        currency=Currency.EUR.value,
        idempotency_key=data_generator.idempotency_key("self"),
        initiated_by=user_id,
    )
    db_session.add(self_tx)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    # Zero amount must be rejected by ck_transfers_amount_positive
    zero_tx = Transfer(
        from_account_id=acc_1_id,
        to_account_id=acc_2_id,
        amount=Decimal("0.00"),
        currency=Currency.EUR.value,
        idempotency_key=data_generator.idempotency_key("zero"),
        initiated_by=user_id,
    )
    db_session.add(zero_tx)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


@pytest.mark.db
async def test_db_foreign_key_restrict_prevents_deleting_account_with_ledger_history(
    db_session: AsyncSession,
    data_generator: SeededDataGenerator,
) -> None:
    user = await _create_test_user(db_session, data_generator, prefix="fkrestrict")
    account = Account(owner_id=user.id, currency=Currency.RUB.value, balance=Decimal("100.00"))
    db_session.add(account)
    await db_session.flush()

    db_session.add(
        LedgerEntry(
            account_id=account.id,
            transfer_id=None,
            operation_type=OperationType.DEPOSIT.value,
            direction=EntryDirection.CREDIT.value,
            amount=Decimal("100.00"),
            balance_after=Decimal("100.00"),
        )
    )
    await db_session.commit()

    with pytest.raises(IntegrityError):
        await db_session.execute(delete(Account).where(Account.id == account.id))
        await db_session.commit()
    await db_session.rollback()


@pytest.mark.db
async def test_db_atomic_transaction_rollback_preserves_balances_and_ledger(
    db_session_factory: async_sessionmaker[AsyncSession],
    data_generator: SeededDataGenerator,
    ledger_verifier: LedgerVerifier,
) -> None:
    async with db_session_factory() as setup_session:
        user = await _create_test_user(setup_session, data_generator, prefix="rollback")
        acc_a = Account(owner_id=user.id, currency=Currency.RUB.value, balance=Decimal("300.00"))
        acc_b = Account(owner_id=user.id, currency=Currency.RUB.value, balance=Decimal("50.00"))
        setup_session.add_all([acc_a, acc_b])
        await setup_session.flush()
        setup_session.add_all(
            [
                LedgerEntry(
                    account_id=acc_a.id,
                    operation_type=OperationType.DEPOSIT.value,
                    direction=EntryDirection.CREDIT.value,
                    amount=Decimal("300.00"),
                    balance_after=Decimal("300.00"),
                ),
                LedgerEntry(
                    account_id=acc_b.id,
                    operation_type=OperationType.DEPOSIT.value,
                    direction=EntryDirection.CREDIT.value,
                    amount=Decimal("50.00"),
                    balance_after=Decimal("50.00"),
                ),
            ]
        )
        await setup_session.commit()
        acc_a_id, acc_b_id = acc_a.id, acc_b.id

    # Simulate partial debit followed by mid-transaction failure and rollback
    async with db_session_factory() as failing_session:
        locked_a = (
            await failing_session.execute(
                select(Account).where(Account.id == acc_a_id).with_for_update()
            )
        ).scalar_one()
        locked_a.balance = Decimal("100.00")
        failing_session.add(
            LedgerEntry(
                account_id=acc_a_id,
                operation_type=OperationType.TRANSFER.value,
                direction=EntryDirection.DEBIT.value,
                amount=Decimal("200.00"),
                balance_after=Decimal("100.00"),
            )
        )
        await failing_session.flush()
        await failing_session.rollback()

    assert await ledger_verifier.fetch_account_balance(acc_a_id) == Decimal("300.00")
    assert await ledger_verifier.fetch_account_balance(acc_b_id) == Decimal("50.00")
    await ledger_verifier.assert_account_ledger_invariant(acc_a_id)
    await ledger_verifier.assert_account_ledger_invariant(acc_b_id)
