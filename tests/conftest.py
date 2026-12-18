import asyncio
import os
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass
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
from framework.clients.accounts_client import AccountsClient
from framework.clients.auth_client import AuthClient
from framework.clients.transfers_client import TransfersClient
from framework.config import TestSettings, get_test_settings
from framework.db.assertions import LedgerVerifier
from framework.factories.payloads import make_user_credentials
from framework.http.requester import AsyncRequester
from framework.models.contracts import UserContract
from framework.utils.seed import SeededDataGenerator, compute_worker_seed, resolve_base_seed
from framework.ws.client import AsyncWSClient

_SEED_STASH_KEY = pytest.StashKey[int]()
_WORKER_STASH_KEY = pytest.StashKey[str]()


@dataclass(frozen=True, slots=True)
class AuthenticatedActor:
    user: UserContract
    password: str
    access_token: str
    refresh_token: str


UserActorFactory = Callable[[str], Awaitable[AuthenticatedActor]]


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--seed",
        action="store",
        default=None,
        type=int,
        help="Deterministic base seed for test data generation (supports pytest-xdist shift).",
    )


def pytest_configure(config: pytest.Config) -> None:
    cli_seed: int | None = config.getoption("--seed")
    base_seed = resolve_base_seed(cli_seed=cli_seed)
    worker_id = os.environ.get("PYTEST_XDIST_WORKER", "master")
    config.stash[_SEED_STASH_KEY] = base_seed
    config.stash[_WORKER_STASH_KEY] = worker_id
    if hasattr(config.option, "hypothesis_seed") and config.option.hypothesis_seed is None:
        config.option.hypothesis_seed = str(compute_worker_seed(base_seed, worker_id))


def pytest_report_header(config: pytest.Config) -> str:
    base_seed = config.stash[_SEED_STASH_KEY]
    worker_id = config.stash[_WORKER_STASH_KEY]
    effective_seed = compute_worker_seed(base_seed, worker_id)
    return (
        f"[LedgerFlow QA] base_seed={base_seed} | worker={worker_id} "
        f"| effective_seed={effective_seed} (reproduce with: pytest --seed={base_seed})"
    )


@pytest.fixture(scope="session")
def test_settings() -> TestSettings:
    return get_test_settings()


@pytest.fixture(scope="session")
def session_seed(pytestconfig: pytest.Config) -> int:
    return pytestconfig.stash[_SEED_STASH_KEY]


@pytest.fixture(scope="session")
def worker_id(pytestconfig: pytest.Config) -> str:
    return pytestconfig.stash[_WORKER_STASH_KEY]


@pytest.fixture(scope="session")
def data_generator(session_seed: int, worker_id: str) -> SeededDataGenerator:
    return SeededDataGenerator(seed=session_seed, worker_id=worker_id)


def _run_alembic_upgrade_sync(database_url: str) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    alembic_cfg = AlembicConfig(str(repo_root / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(repo_root / "alembic"))
    alembic_cfg.attributes["database_url"] = database_url
    alembic_cfg.attributes["configure_logger"] = False
    command.upgrade(alembic_cfg, "head")


@pytest.fixture(scope="session")
async def db_engine(test_settings: TestSettings) -> AsyncGenerator[AsyncEngine]:
    # Apply Alembic migrations (serialized internally via pg_advisory_xact_lock in alembic/env.py)
    await asyncio.to_thread(_run_alembic_upgrade_sync, test_settings.database_url)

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
def ledger_verifier(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> LedgerVerifier:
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
def requester(
    http_client: httpx.AsyncClient,
    test_settings: TestSettings,
) -> AsyncRequester:
    return AsyncRequester(
        http_client,
        max_retries=test_settings.http_max_retries,
        retry_backoff=test_settings.http_retry_backoff,
        extra_secrets=[test_settings.admin_password],
    )


@pytest.fixture(scope="session")
def ws_client(test_settings: TestSettings) -> AsyncWSClient:
    return AsyncWSClient(
        test_settings.ws_base_url,
        extra_secrets=[test_settings.admin_password],
    )


@pytest.fixture(scope="session")
def auth_client(requester: AsyncRequester) -> AuthClient:
    return AuthClient(requester)


@pytest.fixture(scope="session")
def accounts_client(requester: AsyncRequester) -> AccountsClient:
    return AccountsClient(requester)


@pytest.fixture(scope="session")
def transfers_client(requester: AsyncRequester) -> TransfersClient:
    return TransfersClient(requester)


@pytest.fixture(scope="session")
def user_factory(
    auth_client: AuthClient,
    requester: AsyncRequester,
    ws_client: AsyncWSClient,
    data_generator: SeededDataGenerator,
) -> UserActorFactory:
    async def _create_actor(prefix: str = "user") -> AuthenticatedActor:
        creds = make_user_credentials(data_generator, prefix=prefix)
        requester.register_secret(creds.password)
        ws_client.register_secret(creds.password)
        user = await auth_client.register(
            email=creds.email,
            password=creds.password,
            full_name=creds.full_name,
        )
        tokens = await auth_client.login(email=creds.email, password=creds.password)
        return AuthenticatedActor(
            user=user,
            password=creds.password,
            access_token=tokens.access_token,
            refresh_token=tokens.refresh_token,
        )

    return _create_actor


@pytest.fixture(scope="session")
async def admin_actor(
    auth_client: AuthClient,
    test_settings: TestSettings,
) -> AuthenticatedActor:
    tokens = await auth_client.login(
        email=test_settings.admin_email,
        password=test_settings.admin_password,
    )
    admin_user = await auth_client.me(access_token=tokens.access_token)
    assert admin_user.role == "ADMIN"
    return AuthenticatedActor(
        user=admin_user,
        password=test_settings.admin_password,
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
    )
