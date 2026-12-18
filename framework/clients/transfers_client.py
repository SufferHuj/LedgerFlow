import uuid
from collections.abc import Container, Mapping
from decimal import Decimal
from typing import Any

import httpx

from framework.clients.auth_client import bearer_headers
from framework.factories.payloads import make_transfer_payload
from framework.http.requester import AsyncRequester
from framework.models.contracts import TransferContract


class TransfersClient:
    def __init__(self, requester: AsyncRequester) -> None:
        self._requester = requester

    async def create_transfer(
        self,
        *,
        access_token: str,
        from_account_id: uuid.UUID | str,
        to_account_id: uuid.UUID | str,
        amount: Decimal | str,
        idempotency_key: str,
        description: str | None = None,
    ) -> tuple[TransferContract, httpx.Response]:
        payload = make_transfer_payload(
            from_account_id=from_account_id,
            to_account_id=to_account_id,
            amount=amount,
            description=description,
        )
        resp = await self._requester.request_raw(
            "POST",
            "/api/v1/transfers",
            headers=bearer_headers(access_token, extra={"Idempotency-Key": idempotency_key}),
            json_body=payload,
            expected_status={200, 201},
        )
        return TransferContract.model_validate(resp.json()), resp

    async def create_transfer_raw(
        self,
        *,
        access_token: str | None,
        payload: Mapping[str, Any],
        idempotency_key: str | None = None,
        expected_status: int | Container[int] | None = None,
        allow_retries: bool | None = None,
    ) -> httpx.Response:
        extra = {"Idempotency-Key": idempotency_key} if idempotency_key is not None else None
        return await self._requester.request_raw(
            "POST",
            "/api/v1/transfers",
            headers=bearer_headers(access_token, extra=extra),
            json_body=payload,
            expected_status=expected_status,
            allow_retries=allow_retries,
        )

    async def get_transfer(
        self,
        *,
        access_token: str,
        transfer_id: uuid.UUID | str,
    ) -> TransferContract:
        return await self._requester.request_model(
            "GET",
            f"/api/v1/transfers/{transfer_id}",
            headers=bearer_headers(access_token),
            response_model=TransferContract,
            expected_status=200,
        )

    async def get_transfer_raw(
        self,
        *,
        access_token: str | None,
        transfer_id: uuid.UUID | str,
        expected_status: int | Container[int] | None = None,
    ) -> httpx.Response:
        return await self._requester.request_raw(
            "GET",
            f"/api/v1/transfers/{transfer_id}",
            headers=bearer_headers(access_token),
            expected_status=expected_status,
        )
