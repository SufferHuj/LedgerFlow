import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from alembic.config import Config as AlembicConfig
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from alembic import command
from framework.config import TestSettings
from framework.db import LedgerVerifier


def _upgrade_alembic_sync(database_url: str) -> None:
    root = Path(__file__).resolve().parents[2]
    cfg = AlembicConfig(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))
    cfg.attributes["database_url"] = database_url
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session")
async def db_engine(test_settings: TestSettings) -> AsyncIterator[AsyncEngine]:
    await asyncio.to_thread(_upgrade_alembic_sync, test_settings.database_url)
    engine = create_async_engine(
        test_settings.database_url,
        pool_size=5,
        max_overflow=10,
        pool_pre_ping=True,
    )
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture(scope="session")
def db_session_factory(db_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


@pytest.fixture
def ledger_verifier(db_session_factory: async_sessionmaker[AsyncSession]) -> LedgerVerifier:
    return LedgerVerifier(db_session_factory)
