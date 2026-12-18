"""Realistic mixed-workload Locust profile for LedgerFlow API.

Simulates concurrent banking customers registering, funding USD accounts, reading balances
and paginated double-entry ledger statements, executing P2P transfers across shared peer
accounts (exercising PostgreSQL `SELECT ... FOR UPDATE`), and replaying `Idempotency-Key`s.

Enforces automated SLA exit gates (`LOCUST_MAX_FAIL_RATIO`, `LOCUST_MAX_P95_MS`) on shutdown.
"""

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

# Shared pool of active USD account IDs across virtual users to generate real P2P lock contention
_PEER_USD_ACCOUNTS: list[str] = []
_MAX_PEER_POOL_SIZE = 500


@events.quitting.add_listener
def enforce_sla_thresholds(environment: Environment, **_kwargs: Any) -> None:
    max_fail_ratio = float(os.environ.get("LOCUST_MAX_FAIL_RATIO", "0.01"))
    max_p95_ms = float(os.environ.get("LOCUST_MAX_P95_MS", "800.0"))

    total = environment.stats.total
    if total.num_requests == 0:
        logger.error("SLA gate failed: 0 requests were executed.")
        environment.process_exit_code = 1
        return

    fail_ratio = total.fail_ratio
    p95_ms = float(total.get_response_time_percentile(0.95) or 0.0)
    p99_ms = float(total.get_response_time_percentile(0.99) or 0.0)

    logger.info(
        "Locust SLA summary: requests=%d, failures=%d (%.2f%%), p95=%.1f ms, p99=%.1f ms, rps=%.1f",
        total.num_requests,
        total.num_failures,
        fail_ratio * 100.0,
        p95_ms,
        p99_ms,
        total.total_rps,
    )

    if fail_ratio > max_fail_ratio:
        logger.error(
            "SLA gate violated: failure ratio %.4f exceeds threshold %.4f",
            fail_ratio,
            max_fail_ratio,
        )
        environment.process_exit_code = 1

    if p95_ms > max_p95_ms:
        logger.error(
            "SLA gate violated: p95 latency %.1f ms exceeds threshold %.1f ms",
            p95_ms,
            max_p95_ms,
        )
        environment.process_exit_code = 1


class LedgerFlowUser(HttpUser):
    wait_time = between(0.05, 0.25)

    access_token: str
    primary_account_id: str
    secondary_account_id: str

    def _auth_headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self.access_token}"}
        if extra is not None:
            headers.update(extra)
        return headers

    def on_start(self) -> None:
        tag = secrets.token_hex(6)
        email = f"locust.{tag}@ledgerflow.io"
        password = f"LocustPass!{secrets.token_hex(4)}"

        with self.client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": password, "full_name": f"Load User {tag}"},
            name="/api/v1/auth/register",
            catch_response=True,
        ) as reg_resp:
            if reg_resp.status_code != 201:
                reg_resp.failure(f"Registration failed: {reg_resp.status_code}")
                raise StopUser()

        with self.client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password},
            name="/api/v1/auth/login",
            catch_response=True,
        ) as login_resp:
            if login_resp.status_code != 200:
                login_resp.failure(f"Login failed: {login_resp.status_code}")
                raise StopUser()
            self.access_token = str(login_resp.json()["access_token"])

        self.primary_account_id = self._open_usd_account()
        self.secondary_account_id = self._open_usd_account()
        self._fund_account(self.primary_account_id, "5000.00")

        if len(_PEER_USD_ACCOUNTS) < _MAX_PEER_POOL_SIZE:
            _PEER_USD_ACCOUNTS.append(self.primary_account_id)

    def _open_usd_account(self) -> str:
        with self.client.post(
            "/api/v1/accounts",
            headers=self._auth_headers(),
            json={"currency": "USD"},
            name="/api/v1/accounts [POST]",
            catch_response=True,
        ) as resp:
            if resp.status_code != 201:
                resp.failure(f"Account creation failed: {resp.status_code}")
                raise StopUser()
            return str(resp.json()["id"])

    def _fund_account(self, account_id: str, amount: str) -> None:
        idem_key = f"locust-dep-{uuid.uuid4().hex}"
        with self.client.post(
            f"/api/v1/accounts/{account_id}/deposit",
            headers=self._auth_headers({"Idempotency-Key": idem_key}),
            json={"amount": amount},
            name="/api/v1/accounts/[id]/deposit",
            catch_response=True,
        ) as resp:
            if resp.status_code != 200:
                resp.failure(f"Deposit failed: {resp.status_code}")

    def _pick_destination_account(self) -> str:
        candidates = [acc for acc in _PEER_USD_ACCOUNTS if acc != self.primary_account_id]
        if candidates and random.random() < 0.7:
            return random.choice(candidates)
        return self.secondary_account_id

    @task(5)
    def read_account_balance(self) -> None:
        with self.client.get(
            f"/api/v1/accounts/{self.primary_account_id}",
            headers=self._auth_headers(),
            name="/api/v1/accounts/[id]",
            catch_response=True,
        ) as resp:
            if resp.status_code != 200:
                resp.failure(f"Unexpected status on get_account: {resp.status_code}")

    @task(4)
    def transfer_between_accounts(self) -> None:
        destination_id = self._pick_destination_account()
        cents = random.randint(100, 1500)
        amount_str = f"{cents / 100:.2f}"
        idem_key = f"locust-tx-{uuid.uuid4().hex}"

        with self.client.post(
            "/api/v1/transfers",
            headers=self._auth_headers({"Idempotency-Key": idem_key}),
            json={
                "from_account_id": self.primary_account_id,
                "to_account_id": destination_id,
                "amount": amount_str,
                "description": "Locust P2P transfer",
            },
            name="/api/v1/transfers",
            catch_response=True,
        ) as resp:
            if resp.status_code == 201:
                resp.success()
            elif resp.status_code == 409 and resp.json().get("code") == "insufficient_funds":
                resp.success()
                self._fund_account(self.primary_account_id, "1000.00")
            else:
                resp.failure(f"Transfer failed with {resp.status_code}: {resp.text}")

    @task(2)
    def verify_idempotent_replay_under_load(self) -> None:
        idem_key = f"locust-replay-{uuid.uuid4().hex}"
        payload = {
            "from_account_id": self.primary_account_id,
            "to_account_id": self.secondary_account_id,
            "amount": "2.50",
            "description": "Locust idempotency check",
        }

        with self.client.post(
            "/api/v1/transfers",
            headers=self._auth_headers({"Idempotency-Key": idem_key}),
            json=payload,
            name="/api/v1/transfers [idempotent-initial]",
            catch_response=True,
        ) as first_resp:
            if first_resp.status_code != 201:
                first_resp.failure(f"Initial transfer expected 201, got {first_resp.status_code}")
                return
            first_tx_id = first_resp.json().get("id")

        with self.client.post(
            "/api/v1/transfers",
            headers=self._auth_headers({"Idempotency-Key": idem_key}),
            json=payload,
            name="/api/v1/transfers [idempotent-replay]",
            catch_response=True,
        ) as replay_resp:
            if (
                replay_resp.status_code != 200
                or replay_resp.headers.get("X-Idempotent-Replayed") != "true"
                or replay_resp.json().get("id") != first_tx_id
            ):
                replay_resp.failure(f"Broken idempotency replay: status={replay_resp.status_code}")

    @task(2)
    def read_ledger_statement(self) -> None:
        with self.client.get(
            f"/api/v1/accounts/{self.primary_account_id}/ledger?limit=20&offset=0",
            headers=self._auth_headers(),
            name="/api/v1/accounts/[id]/ledger",
            catch_response=True,
        ) as resp:
            if resp.status_code != 200:
                resp.failure(f"Ledger statement failed: {resp.status_code}")

    @task(1)
    def deposit_top_up(self) -> None:
        self._fund_account(self.primary_account_id, "50.00")
