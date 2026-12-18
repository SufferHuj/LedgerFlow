import logging
import os
import random
import secrets
import uuid
from typing import Any

from locust import HttpUser, between, events, task
from locust.env import Environment
from locust.exception import StopUser

logger = logging.getLogger("ledgerflow.loadtest")

_PEER_ACCOUNTS: list[str] = []


@events.quitting.add_listener
def check_sla_gate(environment: Environment, **_kwargs: Any) -> None:
    max_fail = float(os.environ.get("LOCUST_MAX_FAIL_RATIO", "0.01"))
    max_p95 = float(os.environ.get("LOCUST_MAX_P95_MS", "800.0"))
    total = environment.stats.total

    if total.num_requests == 0:
        environment.process_exit_code = 1
        return

    p95 = float(total.get_response_time_percentile(0.95) or 0.0)
    p99 = float(total.get_response_time_percentile(0.99) or 0.0)
    logger.info(
        "Locust SLA summary: requests=%d, failures=%d (%.2f%%), p95=%.1f ms, p99=%.1f ms, rps=%.1f",
        total.num_requests,
        total.num_failures,
        total.fail_ratio * 100.0,
        p95,
        p99,
        total.total_rps,
    )
    if total.fail_ratio > max_fail or p95 > max_p95:
        environment.process_exit_code = 1


class LedgerFlowUser(HttpUser):
    wait_time = between(0.05, 0.25)

    access_token: str
    primary_id: str
    secondary_id: str

    def _hdrs(self, idem: str | None = None) -> dict[str, str]:
        h = {"Authorization": f"Bearer {self.access_token}"}
        if idem is not None:
            h["Idempotency-Key"] = idem
        return h

    def on_start(self) -> None:
        tag = secrets.token_hex(6)
        email, pwd = f"locust.{tag}@ledgerflow.io", f"LocustPass!{secrets.token_hex(4)}"

        with self.client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": pwd, "full_name": f"Load {tag}"},
            name="/api/v1/auth/register",
            catch_response=True,
        ) as r:
            if r.status_code != 201:
                r.failure(f"register {r.status_code}")
                raise StopUser()

        with self.client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": pwd},
            name="/api/v1/auth/login",
            catch_response=True,
        ) as r:
            if r.status_code != 200:
                r.failure(f"login {r.status_code}")
                raise StopUser()
            self.access_token = str(r.json()["access_token"])

        self.primary_id = self._open_usd()
        self.secondary_id = self._open_usd()
        self._deposit(self.primary_id, "5000.00")
        if len(_PEER_ACCOUNTS) < 500:
            _PEER_ACCOUNTS.append(self.primary_id)

    def _open_usd(self) -> str:
        with self.client.post(
            "/api/v1/accounts",
            headers=self._hdrs(),
            json={"currency": "USD"},
            name="/api/v1/accounts [POST]",
            catch_response=True,
        ) as r:
            if r.status_code != 201:
                r.failure(f"create_account {r.status_code}")
                raise StopUser()
            return str(r.json()["id"])

    def _deposit(self, account_id: str, amount: str) -> None:
        with self.client.post(
            f"/api/v1/accounts/{account_id}/deposit",
            headers=self._hdrs(f"ldep-{uuid.uuid4().hex}"),
            json={"amount": amount},
            name="/api/v1/accounts/[id]/deposit",
            catch_response=True,
        ) as r:
            if r.status_code != 200:
                r.failure(f"deposit {r.status_code}")

    @task(5)
    def get_balance(self) -> None:
        with self.client.get(
            f"/api/v1/accounts/{self.primary_id}",
            headers=self._hdrs(),
            name="/api/v1/accounts/[id]",
            catch_response=True,
        ) as r:
            if r.status_code != 200:
                r.failure(f"get_account {r.status_code}")

    @task(4)
    def transfer_p2p(self) -> None:
        peers = [a for a in _PEER_ACCOUNTS if a != self.primary_id]
        dst = random.choice(peers) if peers and random.random() < 0.7 else self.secondary_id
        amount = f"{random.randint(100, 1500) / 100:.2f}"

        with self.client.post(
            "/api/v1/transfers",
            headers=self._hdrs(f"ltx-{uuid.uuid4().hex}"),
            json={"from_account_id": self.primary_id, "to_account_id": dst, "amount": amount},
            name="/api/v1/transfers",
            catch_response=True,
        ) as r:
            if r.status_code == 201:
                r.success()
            elif r.status_code == 409 and r.json().get("code") == "insufficient_funds":
                r.success()
                self._deposit(self.primary_id, "1000.00")
            else:
                r.failure(f"transfer {r.status_code}")

    @task(2)
    def transfer_idempotent_replay(self) -> None:
        key = f"lrep-{uuid.uuid4().hex}"
        body = {
            "from_account_id": self.primary_id,
            "to_account_id": self.secondary_id,
            "amount": "2.50",
        }
        with self.client.post(
            "/api/v1/transfers",
            headers=self._hdrs(key),
            json=body,
            name="/api/v1/transfers [idempotent-initial]",
            catch_response=True,
        ) as r1:
            if r1.status_code != 201:
                r1.failure(f"initial {r1.status_code}")
                return
            tx_id = r1.json().get("id")

        with self.client.post(
            "/api/v1/transfers",
            headers=self._hdrs(key),
            json=body,
            name="/api/v1/transfers [idempotent-replay]",
            catch_response=True,
        ) as r2:
            if (
                r2.status_code != 200
                or r2.headers.get("X-Idempotent-Replayed") != "true"
                or r2.json().get("id") != tx_id
            ):
                r2.failure(f"replay {r2.status_code}")

    @task(2)
    def get_ledger(self) -> None:
        with self.client.get(
            f"/api/v1/accounts/{self.primary_id}/ledger?limit=20&offset=0",
            headers=self._hdrs(),
            name="/api/v1/accounts/[id]/ledger",
            catch_response=True,
        ) as r:
            if r.status_code != 200:
                r.failure(f"ledger {r.status_code}")

    @task(1)
    def top_up(self) -> None:
        self._deposit(self.primary_id, "50.00")
