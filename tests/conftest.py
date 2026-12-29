from typing import Any

import pytest

from framework.config import TestSettings, get_test_settings
from framework.seed import SeededDataGenerator, compute_worker_seed, resolve_base_seed

pytest_plugins = ["tests.fixtures.clients", "tests.fixtures.database"]

_SEED_KEY = pytest.StashKey[int]()
_WORKER_KEY = pytest.StashKey[str]()


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--seed",
        action="store",
        default=None,
        type=int,
        help="Base seed for deterministic data generation (shifts automatically under xdist).",
    )


def pytest_configure(config: pytest.Config) -> None:
    worker = getattr(config, "workerinput", {})
    base_seed = worker.get("ledgerflow_seed")
    if base_seed is None:
        base_seed = resolve_base_seed(cli_seed=config.getoption("--seed"))
    worker_id = worker.get("workerid", "master")
    config.stash[_SEED_KEY] = base_seed
    config.stash[_WORKER_KEY] = worker_id
    if hasattr(config.option, "hypothesis_seed") and config.option.hypothesis_seed is None:
        config.option.hypothesis_seed = str(compute_worker_seed(base_seed, worker_id))


@pytest.hookimpl(optionalhook=True)
def pytest_configure_node(node: Any) -> None:
    # Pass the controller's seed even when neither --seed nor TEST_SEED was supplied.
    node.workerinput["ledgerflow_seed"] = node.config.stash[_SEED_KEY]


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
