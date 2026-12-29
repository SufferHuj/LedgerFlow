"""State that cannot be arranged through the public API."""

from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Account, EntryDirection, LedgerEntry, OperationType, User
from framework.actors import Actor, UserFactory


@pytest.fixture
async def account_near_limit(
    user_factory: UserFactory, db_session_factory: async_sessionmaker[AsyncSession]
) -> tuple[Actor, UUID]:
    actor = await user_factory("overflow")
    account = await actor.open_account("USD")
    balance = Decimal("9999999999995.00")

    # Commit both changes together so the API sees a reconciled account.
    async with db_session_factory.begin() as session:
        await session.execute(
            update(Account).where(Account.id == account.id).values(balance=balance)
        )
        session.add(
            LedgerEntry(
                account_id=account.id,
                operation_type=OperationType.DEPOSIT.value,
                direction=EntryDirection.CREDIT.value,
                amount=balance,
                balance_after=balance,
            )
        )
    return actor, account.id


@pytest.fixture
async def inactive_account_owner(
    user_factory: UserFactory, db_session_factory: async_sessionmaker[AsyncSession]
) -> tuple[Actor, UUID]:
    actor = await user_factory("deactivated")
    account = await actor.open_account("RUB")
    async with db_session_factory.begin() as session:
        await session.execute(update(User).where(User.id == actor.user.id).values(is_active=False))
    return actor, account.id
