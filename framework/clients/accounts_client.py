import uuid
from collections.abc import Container
from decimal import Decimal
from typing import Any

import httpx
from pydantic import TypeAdapter

from framework.clients.auth_client import bearer_headers
from framework.http.requester import AsyncRequester
from framework.models.contracts import AccountContract, CurrencyLiteral, LedgerPageContract

_ACCOUNT_LIST_ADAPTER = TypeAdapter(list[AccountContract])


class AccountsClient:
    def __init__(self, requester: AsyncRequester) -> None:
        self._requester = requester

    async def create_account(
        self,
        *,
        access_token: str,
        currency: CurrencyLiteral = "RUB",
    ) -> AccountContract:
        return await self._requester.request_model(
            "POST",
            "/api/v1/accounts",
            headers=bearer_headers(access_token),
            json_body={"currency": currency},
            response_model=AccountContract,
            expected_status=201,
        )

    async def list_accounts(
        self,
        *,
        access_token: str,
        owner_id: uuid.UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[AccountContract]:
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if owner_id is not None:
            params["owner_id"] = str(owner_id)
        resp = await self._requester.request_raw(
            "GET",
            "/api/v1/accounts",
            params=params,
            headers=bearer_headers(access_token),
            expected_status=200,
        )
        return _ACCOUNT_LIST_ADAPTER.validate_python(resp.json())

    async def list_accounts_raw(
        self,
        *,
        access_token: str | None,
        owner_id: uuid.UUID | None = None,
        expected_status: int | Container[int] | None = None,
    ) -> httpx.Response:
        params: dict[str, Any] = {}
        if owner_id is not None:
            params["owner_id"] = str(owner_id)
        return await self._requester.request_raw(
            "GET",
            "/api/v1/accounts",
            params=params or None,
            headers=bearer_headers(access_token),
            expected_status=expected_status,
        )

    async def get_account(
        self,
        *,
        access_token: str,
        account_id: uuid.UUID | str,
    ) -> AccountContract:
        return await self._requester.request_model(
            "GET",
            f"/api/v1/accounts/{account_id}",
            headers=bearer_headers(access_token),
            response_model=AccountContract,
            expected_status=200,
        )

    async def get_account_raw(
        self,
        *,
        access_token: str | None,
        account_id: uuid.UUID | str,
        expected_status: int | Container[int] | None = None,
    ) -> httpx.Response:
        return await self._requester.request_raw(
            "GET",
            f"/api/v1/accounts/{account_id}",
            headers=bearer_headers(access_token),
            expected_status=expected_status,
        )

    async def deposit(
        self,
        *,
        access_token: str,
        account_id: uuid.UUID | str,
        amount: Decimal | str,
        idempotency_key: str | None = None,
    ) -> tuple[AccountContract, httpx.Response]:
        extra = {"Idempotency-Key": idempotency_key} if idempotency_key is not None else None
        formatted = f"{amount:.2f}" if isinstance(amount, Decimal) else str(amount)
        resp = await self._requester.request_raw(
            "POST",
            f"/api/v1/accounts/{account_id}/deposit",
            headers=bearer_headers(access_token, extra=extra),
            json_body={"amount": formatted},
            expected_status=200,
        )
        return AccountContract.model_validate(resp.json()), resp

    async def deposit_raw(
        self,
        *,
        access_token: str | None,
        account_id: uuid.UUID | str,
        amount: Any,
        idempotency_key: str | None = None,
        expected_status: int | Container[int] | None = None,
    ) -> httpx.Response:
        extra = {"Idempotency-Key": idempotency_key} if idempotency_key is not None else None
        return await self._requester.request_raw(
            "POST",
            f"/api/v1/accounts/{account_id}/deposit",
            headers=bearer_headers(access_token, extra=extra),
            json_body={"amount": amount},
            expected_status=expected_status,
        )

    async def update_status(
        self,
        *,
        access_token: str,
        account_id: uuid.UUID | str,
        status: str,
    ) -> AccountContract:
        return await self._requester.request_model(
            "PATCH",
            f"/api/v1/accounts/{account_id}/status",
            headers=bearer_headers(access_token),
            json_body={"status": status},
            response_model=AccountContract,
            expected_status=200,
        )

    async def update_status_raw(
        self,
        *,
        access_token: str | None,
        account_id: uuid.UUID | str,
        status: Any,
        expected_status: int | Container[int] | None = None,
    ) -> httpx.Response:
        return await self._requester.request_raw(
            "PATCH",
            f"/api/v1/accounts/{account_id}/status",
            headers=bearer_headers(access_token),
            json_body={"status": status},
            expected_status=expected_status,
        )

    async def get_ledger(
        self,
        *,
        access_token: str,
        account_id: uuid.UUID | str,
        limit: int = 50,
        offset: int = 0,
    ) -> LedgerPageContract:
        return await self._requester.request_model(
            "GET",
            f"/api/v1/accounts/{account_id}/ledger",
            params={"limit": limit, "offset": offset},
            headers=bearer_headers(access_token),
            response_model=LedgerPageContract,
            expected_status=200,
        )

    async def get_ledger_raw(
        self,
        *,
        access_token: str | None,
        account_id: uuid.UUID | str,
        expected_status: int | Container[int] | None = None,
    ) -> httpx.Response:
        return await self._requester.request_raw(
            "GET",
            f"/api/v1/accounts/{account_id}/ledger",
            headers=bearer_headers(access_token),
            expected_status=expected_status,
        )
