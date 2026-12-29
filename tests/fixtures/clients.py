from collections.abc import AsyncIterator

import httpx
import pytest

from framework.actors import Actor, UserFactory
from framework.api import LedgerApi
from framework.config import TestSettings
from framework.requester import AsyncRequester
from framework.seed import SeededDataGenerator
from framework.ws import AsyncWSClient


@pytest.fixture(scope="session")
async def http_client(test_settings: TestSettings) -> AsyncIterator[httpx.AsyncClient]:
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
