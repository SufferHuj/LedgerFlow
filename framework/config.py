from functools import lru_cache
from typing import ClassVar

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class TestSettings(BaseSettings):
    __test__: ClassVar[bool] = False
    base_url: str = Field(default="http://127.0.0.1:8000", validation_alias="TEST_BASE_URL")
    ws_base_url: str = Field(default="ws://127.0.0.1:8000", validation_alias="TEST_WS_BASE_URL")
    database_url: str = Field(
        default="postgresql+asyncpg://ledgerflow:ledgerflow_local_dev@127.0.0.1:5432/ledgerflow",
        validation_alias="TEST_DATABASE_URL",
        repr=False,
    )
    http_timeout: float = Field(default=10.0, validation_alias="TEST_HTTP_TIMEOUT")
    http_max_retries: int = Field(default=2, validation_alias="TEST_HTTP_MAX_RETRIES")
    http_retry_backoff: float = Field(default=0.1, validation_alias="TEST_HTTP_RETRY_BACKOFF")

    admin_email: str = Field(
        default="admin@ledgerflow.io",
        validation_alias="BOOTSTRAP_ADMIN_EMAIL",
    )
    admin_password: str = Field(
        default="ChangeMeAdmin123!",
        validation_alias="BOOTSTRAP_ADMIN_PASSWORD",
        repr=False,
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )


@lru_cache(maxsize=1)
def get_test_settings() -> TestSettings:
    return TestSettings()
