import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlencode

import allure
from websockets.asyncio.client import ClientConnection, connect

from framework.masking import mask_data, mask_url


class AccountEventStream:
    def __init__(self, connection: ClientConnection, *, extra_secrets: Iterable[str] = ()) -> None:
        self._conn = connection
        self._buffer: list[dict[str, Any]] = []
        self.received_events: list[dict[str, Any]] = []
        self._secrets = tuple(extra_secrets)

    async def _recv_json(self) -> dict[str, Any]:
        raw = await self._conn.recv()
        parsed = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else str(raw))
        if not isinstance(parsed, dict):
            raise AssertionError(f"Expected JSON object over WebSocket, got: {type(parsed)}")
        self.received_events.append(parsed)
        return parsed

    async def next_event(self, wait_seconds: float = 5.0) -> dict[str, Any]:
        if self._buffer:
            return self._buffer.pop(0)
        async with asyncio.timeout(wait_seconds):
            return await self._recv_json()

    async def wait_for(self, event_name: str, wait_seconds: float = 5.0) -> dict[str, Any]:
        for idx, ev in enumerate(self._buffer):
            if ev.get("event") == event_name:
                return self._buffer.pop(idx)

        try:
            async with asyncio.timeout(wait_seconds):
                while True:
                    ev = await self._recv_json()
                    if ev.get("event") == event_name:
                        return ev
                    self._buffer.append(ev)
        except TimeoutError as exc:
            raise TimeoutError(
                f"Timed out waiting for WS event '{event_name}'. "
                f"Buffered: {mask_data(self._buffer, self._secrets)}"
            ) from exc

    async def collect(
        self,
        count: int,
        *,
        event_name: str | None = None,
        wait_seconds: float = 5.0,
    ) -> list[dict[str, Any]]:
        collected: list[dict[str, Any]] = []
        kept: list[dict[str, Any]] = []
        for ev in self._buffer:
            if len(collected) < count and (event_name is None or ev.get("event") == event_name):
                collected.append(ev)
            else:
                kept.append(ev)
        self._buffer = kept

        try:
            async with asyncio.timeout(wait_seconds):
                while len(collected) < count:
                    ev = await self._recv_json()
                    if event_name is None or ev.get("event") == event_name:
                        collected.append(ev)
                    else:
                        self._buffer.append(ev)
        except TimeoutError as exc:
            raise TimeoutError(
                f"Expected {count} WS events (filter={event_name}), got {len(collected)}."
            ) from exc
        return collected

    async def send_text(self, message: str) -> None:
        await self._conn.send(message)


class AsyncWSClient:
    def __init__(self, ws_base_url: str, *, extra_secrets: Iterable[str] = ()) -> None:
        self._ws_base_url = ws_base_url.rstrip("/")
        self._secrets: set[str] = {s for s in extra_secrets if len(s) >= 4}

    def register_secret(self, secret: str) -> None:
        if len(secret) >= 4:
            self._secrets.add(secret)

    @asynccontextmanager
    async def connect_account(
        self,
        account_id: uuid.UUID | str,
        *,
        access_token: str | None = None,
        query_token: str | None = None,
    ) -> AsyncIterator[AccountEventStream]:
        url = f"{self._ws_base_url}/api/v1/ws/accounts/{account_id}"
        if query_token is not None:
            url = f"{url}?{urlencode({'token': query_token})}"
        headers = {"Authorization": f"Bearer {access_token}"} if access_token is not None else {}
        secrets = tuple(self._secrets)

        with allure.step(f"WS connect {mask_url(url, secrets)}"):
            async with connect(url, additional_headers=headers) as conn:
                stream = AccountEventStream(conn, extra_secrets=secrets)
                try:
                    yield stream
                finally:
                    allure.attach(
                        json.dumps(mask_data(stream.received_events, secrets), indent=2),
                        "WebSocket Events",
                        allure.attachment_type.JSON,
                    )
