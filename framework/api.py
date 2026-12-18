import uuid
from collections.abc import Container, Mapping
from decimal import Decimal
from typing import Any

import httpx
from pydantic import TypeAdapter

from framework.contracts import (
    AccountContract,
    CurrencyLiteral,
    HealthContract,
    LedgerPageContract,
    TokenPairContract,
    TransferContract,
    UserContract,
)
from framework.requester import AsyncRequester

_ACCOUNTS_ADAPTER = TypeAdapter(list[AccountContract])


def _fmt_money(amount: Decimal | str) -> str:
    return f"{amount:.2f}" if isinstance(amount, Decimal) else str(amount)


class LedgerApi:
    """Ergonomic domain API client with optional bound Bearer token."""

    def __init__(self, requester: AsyncRequester, *, token: str | None = None) -> None:
        self._req = requester
        self._token = token

    def with_token(self, token: str | None) -> "LedgerApi":
        return LedgerApi(self._req, token=token)

    def _headers(
        self,
        extra: Mapping[str, str] | None = None,
        *,
        token: str | None = None,
    ) -> dict[str, str]:
        effective = self._token if token is None else token
        hdrs: dict[str, str] = {}
        if effective is not None:
            hdrs["Authorization"] = f"Bearer {effective}"
        if extra:
            hdrs.update(extra)
        return hdrs

    async def raw(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Any = None,
        headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
        expected_status: int | Container[int] | None = None,
        allow_retries: bool | None = None,
        include_auth: bool = True,
    ) -> httpx.Response:
        extra = dict(headers) if headers else {}
        if idempotency_key is not None:
            extra["Idempotency-Key"] = idempotency_key
        req_headers = self._headers(extra) if include_auth else extra
        return await self._req.request(
            method,
            path,
            params=params,
            json_body=json_body,
            headers=req_headers,
            expected_status=expected_status,
            allow_retries=allow_retries,
        )

    async def health(self) -> HealthContract:
        return await self._req.request_model("GET", "/health", response_model=HealthContract)

    async def register(self, *, email: str, password: str, full_name: str) -> UserContract:
        return await self._req.request_model(
            "POST",
            "/api/v1/auth/register",
            json_body={"email": email, "password": password, "full_name": full_name},
            response_model=UserContract,
            expected_status=201,
        )

    async def login(self, *, email: str, password: str) -> TokenPairContract:
        return await self._req.request_model(
            "POST",
            "/api/v1/auth/login",
            json_body={"email": email, "password": password},
            response_model=TokenPairContract,
        )

    async def refresh(self, refresh_token: str) -> TokenPairContract:
        return await self._req.request_model(
            "POST",
            "/api/v1/auth/refresh",
            json_body={"refresh_token": refresh_token},
            response_model=TokenPairContract,
        )

    async def logout(self, refresh_token: str) -> httpx.Response:
        return await self._req.request(
            "POST",
            "/api/v1/auth/logout",
            json_body={"refresh_token": refresh_token},
            expected_status=204,
        )

    async def me(self) -> UserContract:
        return await self._req.request_model(
            "GET",
            "/api/v1/auth/me",
            headers=self._headers(),
            response_model=UserContract,
        )

    async def create_account(self, currency: CurrencyLiteral = "RUB") -> AccountContract:
        return await self._req.request_model(
            "POST",
            "/api/v1/accounts",
            headers=self._headers(),
            json_body={"currency": currency},
            response_model=AccountContract,
            expected_status=201,
        )

    async def list_accounts(
        self,
        *,
        owner_id: uuid.UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[AccountContract]:
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if owner_id is not None:
            params["owner_id"] = str(owner_id)
        resp = await self._req.request(
            "GET",
            "/api/v1/accounts",
            params=params,
            headers=self._headers(),
            expected_status=200,
        )
        return _ACCOUNTS_ADAPTER.validate_python(resp.json())

    async def get_account(self, account_id: uuid.UUID | str) -> AccountContract:
        return await self._req.request_model(
            "GET",
            f"/api/v1/accounts/{account_id}",
            headers=self._headers(),
            response_model=AccountContract,
        )

    async def deposit(
        self,
        account_id: uuid.UUID | str,
        amount: Decimal | str,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[AccountContract, httpx.Response]:
        extra = {"Idempotency-Key": idempotency_key} if idempotency_key is not None else None
        resp = await self._req.request(
            "POST",
            f"/api/v1/accounts/{account_id}/deposit",
            headers=self._headers(extra),
            json_body={"amount": _fmt_money(amount)},
            expected_status=200,
        )
        return AccountContract.model_validate(resp.json()), resp

    async def set_account_status(
        self,
        account_id: uuid.UUID | str,
        status: str,
    ) -> AccountContract:
        return await self._req.request_model(
            "PATCH",
            f"/api/v1/accounts/{account_id}/status",
            headers=self._headers(),
            json_body={"status": status},
            response_model=AccountContract,
        )

    async def get_ledger(
        self,
        account_id: uuid.UUID | str,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> LedgerPageContract:
        return await self._req.request_model(
            "GET",
            f"/api/v1/accounts/{account_id}/ledger",
            params={"limit": limit, "offset": offset},
            headers=self._headers(),
            response_model=LedgerPageContract,
        )

    async def transfer(
        self,
        from_account_id: uuid.UUID | str,
        to_account_id: uuid.UUID | str,
        amount: Decimal | str,
        *,
        idempotency_key: str,
        description: str | None = None,
    ) -> tuple[TransferContract, httpx.Response]:
        body: dict[str, Any] = {
            "from_account_id": str(from_account_id),
            "to_account_id": str(to_account_id),
            "amount": _fmt_money(amount),
        }
        if description is not None:
            body["description"] = description
        resp = await self._req.request(
            "POST",
            "/api/v1/transfers",
            headers=self._headers({"Idempotency-Key": idempotency_key}),
            json_body=body,
            expected_status={200, 201},
        )
        return TransferContract.model_validate(resp.json()), resp

    async def get_transfer(self, transfer_id: uuid.UUID | str) -> TransferContract:
        return await self._req.request_model(
            "GET",
            f"/api/v1/transfers/{transfer_id}",
            headers=self._headers(),
            response_model=TransferContract,
        )
