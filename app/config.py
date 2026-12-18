from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "LedgerFlow API"
    app_version: str = "0.1.0"
    app_env: str = "local"

    database_url: str = (
        "postgresql+asyncpg://ledgerflow:ledgerflow_local_dev@127.0.0.1:5432/ledgerflow"
    )
    db_pool_size: int = 20
    db_max_overflow: int = 20

    jwt_secret_key: str = "local-dev-only-jwt-secret-key-at-least-32-bytes"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    bcrypt_rounds: int = 4

    bootstrap_admin_email: str | None = "admin@ledgerflow.io"
    bootstrap_admin_password: str | None = "ChangeMeAdmin123!"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
