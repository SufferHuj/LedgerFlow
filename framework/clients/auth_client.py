from collections.abc import Container, Mapping
from typing import Any

import httpx

from framework.http.requester import AsyncRequester
from framework.models.contracts import HealthContract, TokenPairContract, UserContract


def bearer_headers(
    access_token: str | None,
    extra: Mapping[str, str] | None = None,
) -> dict[str, str]:
    headers: dict[str, str] = {}
    if access_token is not None:
        headers["Authorization"] = f"Bearer {access_token}"
    if extra is not None:
        headers.update(extra)
    return headers


class AuthClient:
    def __init__(self, requester: AsyncRequester) -> None:
        self._requester = requester

    async def check_health(self) -> HealthContract:
        return await self._requester.request_model(
            "GET",
            "/health",
            response_model=HealthContract,
            expected_status=200,
        )

    async def register(
        self,
        *,
        email: str,
        password: str,
        full_name: str,
    ) -> UserContract:
        return await self._requester.request_model(
            "POST",
            "/api/v1/auth/register",
            json_body={"email": email, "password": password, "full_name": full_name},
            response_model=UserContract,
            expected_status=201,
        )

    async def register_raw(
        self,
        payload: Mapping[str, Any],
        *,
        expected_status: int | Container[int] | None = None,
    ) -> httpx.Response:
        return await self._requester.request_raw(
            "POST",
            "/api/v1/auth/register",
            json_body=payload,
            expected_status=expected_status,
        )

    async def login(self, *, email: str, password: str) -> TokenPairContract:
        return await self._requester.request_model(
            "POST",
            "/api/v1/auth/login",
            json_body={"email": email, "password": password},
            response_model=TokenPairContract,
            expected_status=200,
        )

    async def login_raw(
        self,
        payload: Mapping[str, Any],
        *,
        expected_status: int | Container[int] | None = None,
    ) -> httpx.Response:
        return await self._requester.request_raw(
            "POST",
            "/api/v1/auth/login",
            json_body=payload,
            expected_status=expected_status,
        )

    async def refresh(self, *, refresh_token: str) -> TokenPairContract:
        return await self._requester.request_model(
            "POST",
            "/api/v1/auth/refresh",
            json_body={"refresh_token": refresh_token},
            response_model=TokenPairContract,
            expected_status=200,
        )

    async def refresh_raw(
        self,
        *,
        refresh_token: str,
        expected_status: int | Container[int] | None = None,
    ) -> httpx.Response:
        return await self._requester.request_raw(
            "POST",
            "/api/v1/auth/refresh",
            json_body={"refresh_token": refresh_token},
            expected_status=expected_status,
        )

    async def logout(self, *, refresh_token: str) -> httpx.Response:
        return await self._requester.request_raw(
            "POST",
            "/api/v1/auth/logout",
            json_body={"refresh_token": refresh_token},
            expected_status=204,
        )

    async def logout_raw(
        self,
        *,
        refresh_token: str,
        expected_status: int | Container[int] | None = None,
    ) -> httpx.Response:
        return await self._requester.request_raw(
            "POST",
            "/api/v1/auth/logout",
            json_body={"refresh_token": refresh_token},
            expected_status=expected_status,
        )

    async def me(self, *, access_token: str) -> UserContract:
        return await self._requester.request_model(
            "GET",
            "/api/v1/auth/me",
            headers=bearer_headers(access_token),
            response_model=UserContract,
            expected_status=200,
        )

    async def me_raw(
        self,
        *,
        access_token: str | None = None,
        expected_status: int | Container[int] | None = None,
    ) -> httpx.Response:
        return await self._requester.request_raw(
            "GET",
            "/api/v1/auth/me",
            headers=bearer_headers(access_token),
            expected_status=expected_status,
        )
