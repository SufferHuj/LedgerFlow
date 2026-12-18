import pytest
from pydantic import ValidationError

from app.config import Settings
from framework.config import TestSettings
from framework.utils.seed import SeededDataGenerator, compute_worker_seed, resolve_base_seed


@pytest.mark.unit
def test_resolve_base_seed_precedence() -> None:
    assert resolve_base_seed(cli_seed=42, env={"TEST_SEED": "999"}) == 42
    assert resolve_base_seed(cli_seed=None, env={"TEST_SEED": "777"}) == 777
    generated = resolve_base_seed(cli_seed=None, env={})
    assert 100_000_000 <= generated < 1_000_000_000


@pytest.mark.unit
def test_worker_seed_shift_for_xdist_workers_is_deterministic_and_distinct() -> None:
    base = 123_456
    master_seed = compute_worker_seed(base, "master")
    gw0_seed = compute_worker_seed(base, "gw0")
    gw1_seed = compute_worker_seed(base, "gw1")
    gw2_seed = compute_worker_seed(base, "gw2")

    assert master_seed == base
    assert len({master_seed, gw0_seed, gw1_seed, gw2_seed}) == 4
    assert compute_worker_seed(base, "gw1") == gw1_seed


@pytest.mark.unit
def test_seeded_data_generator_reproducibility() -> None:
    gen_a = SeededDataGenerator(seed=20261218, worker_id="gw0", run_nonce="fixed0")
    gen_b = SeededDataGenerator(seed=20261218, worker_id="gw0", run_nonce="fixed0")
    gen_other_worker = SeededDataGenerator(seed=20261218, worker_id="gw1", run_nonce="fixed0")

    emails_a = [gen_a.unique_email() for _ in range(3)]
    emails_b = [gen_b.unique_email() for _ in range(3)]
    emails_other = [gen_other_worker.unique_email() for _ in range(3)]

    assert emails_a == emails_b
    assert set(emails_a).isdisjoint(set(emails_other))
    assert gen_a.idempotency_key() == gen_b.idempotency_key()
    assert gen_a.full_name() == gen_b.full_name()
    assert gen_a.password() == gen_b.password()


@pytest.mark.unit
def test_settings_reads_environment_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_BASE_URL", "http://10.0.0.5:9000")
    monkeypatch.setenv("TEST_HTTP_MAX_RETRIES", "5")
    settings = TestSettings(_env_file=None)

    assert settings.base_url == "http://10.0.0.5:9000"
    assert settings.http_max_retries == 5


@pytest.mark.unit
def test_sut_settings_blocks_insecure_defaults_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in ("JWT_SECRET_KEY", "BCRYPT_ROUNDS", "BOOTSTRAP_ADMIN_PASSWORD"):
        monkeypatch.delenv(var, raising=False)

    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(
            _env_file=None,
            app_env="production",
        )

    with pytest.raises(ValidationError, match="BCRYPT_ROUNDS"):
        Settings(
            _env_file=None,
            app_env="production",
            jwt_secret_key="prod-strong-random-jwt-signing-secret-key-2026!",
            bcrypt_rounds=4,
            bootstrap_admin_password="ProdStrongAdminPassword!99",
        )

    with pytest.raises(ValidationError, match="BOOTSTRAP_ADMIN_PASSWORD"):
        Settings(
            _env_file=None,
            app_env="production",
            jwt_secret_key="prod-strong-random-jwt-signing-secret-key-2026!",
            bcrypt_rounds=12,
            bootstrap_admin_password="ChangeMeAdmin123!",
        )

    valid_prod = Settings(
        _env_file=None,
        app_env="production",
        jwt_secret_key="prod-strong-random-jwt-signing-secret-key-2026!",
        bcrypt_rounds=12,
        bootstrap_admin_password="ProdStrongAdminPassword!99",
    )
    assert valid_prod.bcrypt_rounds == 12
