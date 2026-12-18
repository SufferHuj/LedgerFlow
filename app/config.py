from decimal import Decimal
from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_NON_PROD_ENVS: frozenset[str] = frozenset({"local", "test", "ci", "docker"})
_INSECURE_DEFAULT_SECRETS: frozenset[str] = frozenset(
    {
        "local-dev-only-jwt-secret-key-at-least-32-bytes",
        "local-docker-dev-jwt-secret-key-min-32-chars",
        "replace-with-local-random-secret-key-at-least-32-chars",
    }
)
_INSECURE_DEFAULT_ADMIN_PASSWORDS: frozenset[str] = frozenset({"ChangeMeAdmin123!"})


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
    bcrypt_rounds: int = 12

    max_account_balance: Decimal = Decimal("9999999999999.99")

    bootstrap_admin_email: str | None = "admin@ledgerflow.io"
    bootstrap_admin_password: str | None = "ChangeMeAdmin123!"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @model_validator(mode="after")
    def validate_security_posture(self) -> "Settings":
        if len(self.jwt_secret_key.encode("utf-8")) < 32:
            raise ValueError("JWT_SECRET_KEY must be at least 32 bytes long.")
        if not (4 <= self.bcrypt_rounds <= 16):
            raise ValueError("BCRYPT_ROUNDS must be between 4 and 16.")

        if self.app_env.strip().lower() not in _NON_PROD_ENVS:
            if self.jwt_secret_key in _INSECURE_DEFAULT_SECRETS:
                raise ValueError(
                    "Insecure default JWT_SECRET_KEY is forbidden outside local/test/ci/docker."
                )
            if self.bcrypt_rounds < 10:
                raise ValueError("BCRYPT_ROUNDS must be >= 10 in production-like environments.")
            if (
                self.bootstrap_admin_password is not None
                and self.bootstrap_admin_password in _INSECURE_DEFAULT_ADMIN_PASSWORDS
            ):
                raise ValueError(
                    "Default BOOTSTRAP_ADMIN_PASSWORD is forbidden outside local/test/ci/docker."
                )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
