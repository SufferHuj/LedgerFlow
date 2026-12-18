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
from framework.db import LedgerVerifier
from framework.seed import SeededDataGenerator

_DUMMY_HASH = "$2b$04$placeholderhashforasyncdbtests00000000000000000000000"


async def _insert_user(session: AsyncSession, gen: SeededDataGenerator, prefix: str) -> User:
    user = User(
        email=gen.unique_email(prefix=prefix),
        password_hash=_DUMMY_HASH,
        full_name=gen.full_name(),
        role=UserRole.USER.value,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


@pytest.mark.db
async def test_crud_and_ledger_invariant(
    db_session: AsyncSession,
    data_gen: SeededDataGenerator,
    ledger_verifier: LedgerVerifier,
) -> None:
    user = await _insert_user(db_session, data_gen, "crud")
    acc = Account(owner_id=user.id, currency=Currency.USD.value, balance=Decimal("250.75"))
    db_session.add(acc)
    await db_session.flush()
    db_session.add(
        LedgerEntry(
            account_id=acc.id,
            operation_type=OperationType.DEPOSIT.value,
            direction=EntryDirection.CREDIT.value,
            amount=Decimal("250.75"),
            balance_after=Decimal("250.75"),
        )
    )
    await db_session.commit()

    stored = (await db_session.execute(select(Account).where(Account.id == acc.id))).scalar_one()
    assert stored.balance == Decimal("250.75") and isinstance(stored.balance, Decimal)
    assert await ledger_verifier.assert_ledger_invariant(acc.id) == Decimal("250.75")


@pytest.mark.db
async def test_unique_email_and_idempotency_triplet(
    db_session: AsyncSession,
    data_gen: SeededDataGenerator,
) -> None:
    u1 = await _insert_user(db_session, data_gen, "uq_a")
    u2 = await _insert_user(db_session, data_gen, "uq_b")
    u1_id, u1_email, u2_id = u1.id, u1.email, u2.id

    db_session.add(User(email=u1_email, password_hash=_DUMMY_HASH, full_name="Dup"))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    key = data_gen.idempotency_key("db-idem")
    db_session.add_all(
        [
            IdempotencyRecord(
                user_id=u1_id,
                endpoint="POST:/api/v1/transfers",
                idempotency_key=key,
                request_hash="a" * 64,
                status_code=201,
                response_body={"id": "tx-1"},
            ),
            IdempotencyRecord(
                user_id=u2_id,
                endpoint="POST:/api/v1/transfers",
                idempotency_key=key,
                request_hash="b" * 64,
                status_code=201,
                response_body={"id": "tx-2"},
            ),
        ]
    )
    await db_session.commit()

    db_session.add(
        IdempotencyRecord(
            user_id=u1_id,
            endpoint="POST:/api/v1/transfers",
            idempotency_key=key,
            request_hash="a" * 64,
            status_code=201,
            response_body={"id": "tx-1"},
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


@pytest.mark.db
async def test_check_constraints_reject_negative_balance_self_and_zero_transfers(
    db_session: AsyncSession,
    data_gen: SeededDataGenerator,
) -> None:
    user = await _insert_user(db_session, data_gen, "checks")
    uid = user.id

    db_session.add(
        Account(
            owner_id=uid,
            currency=Currency.RUB.value,
            balance=Decimal("-0.01"),
            status=AccountStatus.ACTIVE.value,
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    acc1 = Account(owner_id=uid, currency=Currency.EUR.value, balance=Decimal("0.00"))
    acc2 = Account(owner_id=uid, currency=Currency.EUR.value, balance=Decimal("0.00"))
    db_session.add_all([acc1, acc2])
    await db_session.commit()
    acc1_id, acc2_id = acc1.id, acc2.id

    for src, dst, amt in [
        (acc1_id, acc1_id, Decimal("10.00")),
        (acc1_id, acc2_id, Decimal("0.00")),
    ]:
        db_session.add(
            Transfer(
                from_account_id=src,
                to_account_id=dst,
                amount=amt,
                currency=Currency.EUR.value,
                idempotency_key=data_gen.idempotency_key("ck"),
                initiated_by=uid,
            )
        )
        with pytest.raises(IntegrityError):
            await db_session.commit()
        await db_session.rollback()


@pytest.mark.db
async def test_fk_restrict_blocks_deleting_account_with_ledger(
    db_session: AsyncSession,
    data_gen: SeededDataGenerator,
) -> None:
    user = await _insert_user(db_session, data_gen, "fk")
    acc = Account(owner_id=user.id, currency=Currency.RUB.value, balance=Decimal("100.00"))
    db_session.add(acc)
    await db_session.flush()
    db_session.add(
        LedgerEntry(
            account_id=acc.id,
            operation_type=OperationType.DEPOSIT.value,
            direction=EntryDirection.CREDIT.value,
            amount=Decimal("100.00"),
            balance_after=Decimal("100.00"),
        )
    )
    await db_session.commit()
    acc_id = acc.id

    with pytest.raises(IntegrityError):
        await db_session.execute(delete(Account).where(Account.id == acc_id))
        await db_session.commit()
    await db_session.rollback()


@pytest.mark.db
async def test_transaction_rollback_leaves_balance_and_ledger_untouched(
    db_session_factory: async_sessionmaker[AsyncSession],
    data_gen: SeededDataGenerator,
    ledger_verifier: LedgerVerifier,
) -> None:
    async with db_session_factory() as s:
        user = await _insert_user(s, data_gen, "rb")
        acc = Account(owner_id=user.id, currency=Currency.RUB.value, balance=Decimal("300.00"))
        s.add(acc)
        await s.flush()
        s.add(
            LedgerEntry(
                account_id=acc.id,
                operation_type=OperationType.DEPOSIT.value,
                direction=EntryDirection.CREDIT.value,
                amount=Decimal("300.00"),
                balance_after=Decimal("300.00"),
            )
        )
        await s.commit()
        acc_id = acc.id

    async with db_session_factory() as failing:
        locked = (
            await failing.execute(select(Account).where(Account.id == acc_id).with_for_update())
        ).scalar_one()
        locked.balance = Decimal("100.00")
        failing.add(
            LedgerEntry(
                account_id=acc_id,
                operation_type=OperationType.TRANSFER.value,
                direction=EntryDirection.DEBIT.value,
                amount=Decimal("200.00"),
                balance_after=Decimal("100.00"),
            )
        )
        await failing.flush()
        await failing.rollback()

    assert await ledger_verifier.balance(acc_id) == Decimal("300.00")
    assert await ledger_verifier.assert_ledger_invariant(acc_id) == Decimal("300.00")
