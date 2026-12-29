import os
import random
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field

from faker import Faker

_WORKER_OFFSET_STRIDE = 100_003
_WORKER_INDEX_RE = re.compile(r"^gw(\d+)$")


@dataclass(frozen=True, slots=True)
class UserCredentials:
    email: str
    password: str = field(repr=False)
    full_name: str

    def register_payload(self) -> dict[str, str]:
        return {"email": self.email, "password": self.password, "full_name": self.full_name}

    def login_payload(self) -> dict[str, str]:
        return {"email": self.email, "password": self.password}


def resolve_base_seed(cli_seed: int | None = None, env: Mapping[str, str] | None = None) -> int:
    if cli_seed is not None:
        return int(cli_seed)
    raw = (os.environ if env is None else env).get("TEST_SEED", "").strip()
    return int(raw) if raw else secrets.randbelow(900_000_000) + 100_000_000


def compute_worker_seed(base_seed: int, worker_id: str | None = None) -> int:
    if not worker_id or worker_id == "master":
        return base_seed
    match = _WORKER_INDEX_RE.match(worker_id.strip())
    if match is not None:
        return base_seed + (int(match.group(1)) + 1) * _WORKER_OFFSET_STRIDE
    offset = sum((idx + 1) * ord(ch) for idx, ch in enumerate(worker_id))
    return base_seed + offset * 997


class SeededDataGenerator:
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
        # Per-session nonce prevents email/key collisions across repeated --seed runs on local DB.
        self.run_nonce = secrets.token_hex(3) if run_nonce is None else run_nonce
        self._rng = random.Random(self.effective_seed)
        self._faker = Faker()
        self._faker.seed_instance(self.effective_seed)
        self._seq = 0

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def unique_email(self, prefix: str = "qa") -> str:
        seq = self._next_seq()
        token = self._rng.randint(100_000, 999_999)
        worker = self.worker_id.replace("-", "_")
        return f"{prefix}.{worker}.{self.run_nonce}.{seq}.{token}@ledgerflow.io"

    def full_name(self) -> str:
        return str(self._faker.name())

    def password(self) -> str:
        return f"QaPass!{self._rng.randint(10_000, 99_999)}#"

    def idempotency_key(self, prefix: str = "idem") -> str:
        seq = self._next_seq()
        return f"{prefix}-{self.worker_id}-{self.run_nonce}-{seq}-{self._rng.getrandbits(48):012x}"

    def user_credentials(self, prefix: str = "qa") -> UserCredentials:
        return UserCredentials(
            email=self.unique_email(prefix=prefix),
            password=self.password(),
            full_name=self.full_name(),
        )
