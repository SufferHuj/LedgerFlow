import pytest
from pydantic import ValidationError

from app.config import Settings
from framework.config import TestSettings
from framework.seed import SeededDataGenerator, compute_worker_seed, resolve_base_seed


@pytest.mark.unit
def test_seed_resolution_and_xdist_worker_shifts() -> None:
    assert resolve_base_seed(cli_seed=42, env={"TEST_SEED": "999"}) == 42
    assert resolve_base_seed(cli_seed=None, env={"TEST_SEED": "777"}) == 777
    assert 100_000_000 <= resolve_base_seed(cli_seed=None, env={}) < 1_000_000_000

    seeds = [compute_worker_seed(123_456, w) for w in ("master", "gw0", "gw1", "gw2")]
    assert seeds[0] == 123_456
    assert len(set(seeds)) == 4
    assert compute_worker_seed(123_456, "gw1") == seeds[2]

    g1 = SeededDataGenerator(seed=20261218, worker_id="gw0", run_nonce="fixed0")
    g2 = SeededDataGenerator(seed=20261218, worker_id="gw0", run_nonce="fixed0")
    g_other = SeededDataGenerator(seed=20261218, worker_id="gw1", run_nonce="fixed0")

    emails_1 = [g1.unique_email() for _ in range(3)]
    assert emails_1 == [g2.unique_email() for _ in range(3)]
    assert emails_1[0] != g_other.unique_email()
    assert g1.idempotency_key() == g2.idempotency_key()
    assert g1.user_credentials() == g2.user_credentials()


@pytest.mark.unit
def test_settings_env_overrides_and_prod_security_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_BASE_URL", "http://10.0.0.5:9000")
    monkeypatch.setenv("TEST_HTTP_MAX_RETRIES", "5")
    qa_cfg = TestSettings(_env_file=None)
    assert qa_cfg.base_url == "http://10.0.0.5:9000" and qa_cfg.http_max_retries == 5

    for var in ("JWT_SECRET_KEY", "BCRYPT_ROUNDS", "BOOTSTRAP_ADMIN_PASSWORD"):
        monkeypatch.delenv(var, raising=False)

    strong_jwt = "prod-strong-random-jwt-signing-secret-key-2026!"
    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(_env_file=None, app_env="production")
    with pytest.raises(ValidationError, match="BCRYPT_ROUNDS"):
        Settings(
            _env_file=None,
            app_env="production",
            jwt_secret_key=strong_jwt,
            bcrypt_rounds=4,
            bootstrap_admin_password="ProdStrongAdminPassword!99",
        )
    with pytest.raises(ValidationError, match="BOOTSTRAP_ADMIN_PASSWORD"):
        Settings(
            _env_file=None,
            app_env="production",
            jwt_secret_key=strong_jwt,
            bcrypt_rounds=12,
            bootstrap_admin_password="ChangeMeAdmin123!",
        )

    ok_prod = Settings(
        _env_file=None,
        app_env="production",
        jwt_secret_key=strong_jwt,
        bcrypt_rounds=12,
        bootstrap_admin_password="ProdStrongAdminPassword!99",
    )
    assert ok_prod.bcrypt_rounds == 12
