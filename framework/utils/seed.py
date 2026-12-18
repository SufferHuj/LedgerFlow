import os
import random
import re
import secrets
from collections.abc import Mapping

from faker import Faker

_WORKER_OFFSET_STRIDE = 100_003
_WORKER_INDEX_RE = re.compile(r"^gw(\d+)$")


def resolve_base_seed(
    cli_seed: int | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    if cli_seed is not None:
        return int(cli_seed)

    source_env = os.environ if env is None else env
    raw_env_seed = source_env.get("TEST_SEED")
    if raw_env_seed is not None and raw_env_seed.strip():
        return int(raw_env_seed.strip())

    return secrets.randbelow(900_000_000) + 100_000_000


def compute_worker_seed(base_seed: int, worker_id: str | None = None) -> int:
    if not worker_id or worker_id == "master":
        return base_seed

    match = _WORKER_INDEX_RE.match(worker_id.strip())
    if match is not None:
        worker_index = int(match.group(1)) + 1
        return base_seed + worker_index * _WORKER_OFFSET_STRIDE

    # Fallback deterministic shift for non-standard worker identifiers
    deterministic_offset = sum((idx + 1) * ord(ch) for idx, ch in enumerate(worker_id))
    return base_seed + deterministic_offset * 997


class SeededDataGenerator:
    """Isolated deterministic data generator tied to a pytest session/worker seed.

    Uses `effective_seed` for all pseudo-random sequences (Faker names, passwords, numeric tokens)
    while incorporating a per-session `run_nonce` into database-unique identifiers (`unique_email`,
    `idempotency_key`) so repeated `--seed=<N>` runs against a persistent local PostgreSQL volume
    never collide on historical rows.
    """

    def __init__(
        self,
        seed: int,
        worker_id: str = "master",
        *,
        run_nonce: str | None = None,
    ) -> None:
        self.base_seed = seed
        self.worker_id = worker_id
        self.effective_seed = compute_worker_seed(seed, worker_id)
        self.run_nonce = secrets.token_hex(3) if run_nonce is None else run_nonce
        self._rng = random.Random(self.effective_seed)
        self._faker = Faker()
        self._faker.seed_instance(self.effective_seed)
        self._counter = 0

    def _next_seq(self) -> int:
        self._counter += 1
        return self._counter

    def unique_email(self, prefix: str = "qa") -> str:
        seq = self._next_seq()
        token = self._rng.randint(100_000, 999_999)
        safe_worker = self.worker_id.replace("-", "_")
        return f"{prefix}.{safe_worker}.{self.run_nonce}.{seq}.{token}@ledgerflow.io"

    def full_name(self) -> str:
        return str(self._faker.name())

    def password(self) -> str:
        suffix = self._rng.randint(10_000, 99_999)
        return f"QaPass!{suffix}#"

    def idempotency_key(self, prefix: str = "idem") -> str:
        seq = self._next_seq()
        rand_hex = f"{self._rng.getrandbits(48):012x}"
        return f"{prefix}-{self.worker_id}-{self.run_nonce}-{seq}-{rand_hex}"
