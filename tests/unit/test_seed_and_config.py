import pytest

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
