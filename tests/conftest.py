import asyncio
import os
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from alembic.config import Config as AlembicConfig
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from alembic import command
from framework.api import LedgerApi
from framework.config import TestSettings, get_test_settings
from framework.contracts import AccountContract, CurrencyLiteral, UserContract
from framework.db import LedgerVerifier
from framework.requester import AsyncRequester
from framework.seed import SeededDataGenerator, compute_worker_seed, resolve_base_seed
from framework.ws import AsyncWSClient

_SEED_KEY = pytest.StashKey[int]()
_WORKER_KEY = pytest.StashKey[str]()


@dataclass(frozen=True, slots=True)
class Actor:
    user: UserContract
    password: str
    access_token: str
    refresh_token: str
    api: LedgerApi

    async def open_account(
        self,
        currency: CurrencyLiteral = "RUB",
        deposit: Decimal | str | None = None,
    ) -> AccountContract:
        acc = await self.api.create_account(currency)
        if deposit is not None:
            acc, _ = await self.api.deposit(acc.id, deposit)
        return acc


UserFactory = Callable[[str], Awaitable[Actor]]


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--seed",
        action="store",
        default=None,
        type=int,
        help="Base seed for deterministic data generation (shifts automatically under xdist).",
    )


def pytest_configure(config: pytest.Config) -> None:
    base_seed = resolve_base_seed(cli_seed=config.getoption("--seed"))
    worker_id = os.environ.get("PYTEST_XDIST_WORKER", "master")
    config.stash[_SEED_KEY] = base_seed
    config.stash[_WORKER_KEY] = worker_id
    if hasattr(config.option, "hypothesis_seed") and config.option.hypothesis_seed is None:
        config.option.hypothesis_seed = str(compute_worker_seed(base_seed, worker_id))


def pytest_report_header(config: pytest.Config) -> str:
    base_seed = config.stash[_SEED_KEY]
    worker_id = config.stash[_WORKER_KEY]
    eff = compute_worker_seed(base_seed, worker_id)
    return f"[LedgerFlow QA] seed={base_seed} worker={worker_id} effective={eff}"


@pytest.fixture(scope="session")
def test_settings() -> TestSettings:
    return get_test_settings()


@pytest.fixture(scope="session")
def session_seed(pytestconfig: pytest.Config) -> int:
    return pytestconfig.stash[_SEED_KEY]


@pytest.fixture(scope="session")
def worker_id(pytestconfig: pytest.Config) -> str:
    return pytestconfig.stash[_WORKER_KEY]


@pytest.fixture(scope="session")
def data_gen(session_seed: int, worker_id: str) -> SeededDataGenerator:
    return SeededDataGenerator(seed=session_seed, worker_id=worker_id)


def _upgrade_alembic_sync(database_url: str) -> None:
    root = Path(__file__).resolve().parent.parent
    cfg = AlembicConfig(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))
    cfg.attributes["database_url"] = database_url
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session")
async def db_engine(test_settings: TestSettings) -> AsyncGenerator[AsyncEngine]:
    await asyncio.to_thread(_upgrade_alembic_sync, test_settings.database_url)
    engine = create_async_engine(
        test_settings.database_url,
        pool_size=5,
        max_overflow=10,
        pool_pre_ping=True,
    )
    yield engine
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
async def db_session(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncSession]:
    async with db_session_factory() as session:
        yield session
        await session.rollback()


@pytest.fixture(scope="session")
def ledger_verifier(db_session_factory: async_sessionmaker[AsyncSession]) -> LedgerVerifier:
    return LedgerVerifier(db_session_factory)


@pytest.fixture(scope="session")
async def http_client(test_settings: TestSettings) -> AsyncGenerator[httpx.AsyncClient]:
    limits = httpx.Limits(max_connections=60, max_keepalive_connections=30)
    async with httpx.AsyncClient(
        base_url=test_settings.base_url,
        timeout=test_settings.http_timeout,
        limits=limits,
    ) as client:
        yield client


@pytest.fixture(scope="session")
def requester(http_client: httpx.AsyncClient, test_settings: TestSettings) -> AsyncRequester:
    return AsyncRequester(
        http_client,
        max_retries=test_settings.http_max_retries,
        retry_backoff=test_settings.http_retry_backoff,
        extra_secrets=[test_settings.admin_password],
    )


@pytest.fixture(scope="session")
def api(requester: AsyncRequester) -> LedgerApi:
    return LedgerApi(requester)


@pytest.fixture(scope="session")
def ws_client(test_settings: TestSettings) -> AsyncWSClient:
    return AsyncWSClient(test_settings.ws_base_url, extra_secrets=[test_settings.admin_password])


@pytest.fixture(scope="session")
def user_factory(
    api: LedgerApi,
    requester: AsyncRequester,
    ws_client: AsyncWSClient,
    data_gen: SeededDataGenerator,
) -> UserFactory:
    async def _create(prefix: str = "user") -> Actor:
        creds = data_gen.user_credentials(prefix=prefix)
        requester.register_secret(creds.password)
        ws_client.register_secret(creds.password)
        user = await api.register(
            email=creds.email,
            password=creds.password,
            full_name=creds.full_name,
        )
        tokens = await api.login(email=creds.email, password=creds.password)
        return Actor(
            user=user,
            password=creds.password,
            access_token=tokens.access_token,
            refresh_token=tokens.refresh_token,
            api=api.with_token(tokens.access_token),
        )

    return _create


@pytest.fixture(scope="session")
async def admin_actor(api: LedgerApi, test_settings: TestSettings) -> Actor:
    tokens = await api.login(email=test_settings.admin_email, password=test_settings.admin_password)
    admin_api = api.with_token(tokens.access_token)
    admin_user = await admin_api.me()
    assert admin_user.role == "ADMIN"
    return Actor(
        user=admin_user,
        password=test_settings.admin_password,
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        api=admin_api,
    )
