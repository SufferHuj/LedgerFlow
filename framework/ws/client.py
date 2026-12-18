import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlencode

import allure
from websockets.asyncio.client import ClientConnection, connect

from framework.utils.masking import mask_data, mask_url


class AccountEventStream:
    """Active WebSocket event stream wrapper with buffered async waiting helpers."""

    def __init__(
        self,
        connection: ClientConnection,
        *,
        extra_secrets: Iterable[str] = (),
    ) -> None:
        self._conn = connection
        self._buffer: list[dict[str, Any]] = []
        self.received_events: list[dict[str, Any]] = []
        self._extra_secrets = tuple(extra_secrets)

    @property
    def close_code(self) -> int | None:
        return self._conn.close_code

    async def _recv_json(self) -> dict[str, Any]:
        raw = await self._conn.recv()
        text = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
        parsed = json.loads(text)
        if not isinstance(parsed, dict):
            raise AssertionError(f"Expected JSON object over WebSocket, got: {type(parsed)}")
        self.received_events.append(parsed)
        return parsed

    async def next_event(self, wait_seconds: float = 5.0) -> dict[str, Any]:
        if self._buffer:
            return self._buffer.pop(0)
        async with asyncio.timeout(wait_seconds):
            return await self._recv_json()

    async def wait_for_event(self, event_name: str, wait_seconds: float = 5.0) -> dict[str, Any]:
        for idx, buffered in enumerate(self._buffer):
            if buffered.get("event") == event_name:
                return self._buffer.pop(idx)

        try:
            async with asyncio.timeout(wait_seconds):
                while True:
                    event = await self._recv_json()
                    if event.get("event") == event_name:
                        return event
                    self._buffer.append(event)
        except TimeoutError as exc:
            raise TimeoutError(
                f"Timed out waiting for WebSocket event '{event_name}'. "
                f"Buffered events: {mask_data(self._buffer, self._extra_secrets)}"
            ) from exc

    async def collect_events(
        self,
        count: int,
        *,
        event_name: str | None = None,
        wait_seconds: float = 5.0,
    ) -> list[dict[str, Any]]:
        collected: list[dict[str, Any]] = []

        if event_name is None:
            while self._buffer and len(collected) < count:
                collected.append(self._buffer.pop(0))
        else:
            remaining_buf: list[dict[str, Any]] = []
            for item in self._buffer:
                if item.get("event") == event_name and len(collected) < count:
                    collected.append(item)
                else:
                    remaining_buf.append(item)
            self._buffer = remaining_buf

        try:
            async with asyncio.timeout(wait_seconds):
                while len(collected) < count:
                    event = await self._recv_json()
                    if event_name is None or event.get("event") == event_name:
                        collected.append(event)
                    else:
                        self._buffer.append(event)
        except TimeoutError as exc:
            raise TimeoutError(
                f"Expected {count} WebSocket events (filter={event_name}), "
                f"received {len(collected)} within {wait_seconds}s."
            ) from exc

        return collected

    async def send_text(self, message: str) -> None:
        await self._conn.send(message)


class AsyncWSClient:
    """Async WebSocket client for LedgerFlow real-time account streams."""

    def __init__(self, ws_base_url: str, *, extra_secrets: Iterable[str] = ()) -> None:
        self._ws_base_url = ws_base_url.rstrip("/")
        self._extra_secrets: set[str] = {s for s in extra_secrets if s}

    def register_secret(self, secret: str) -> None:
        if secret and len(secret) >= 4:
            self._extra_secrets.add(secret)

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

        headers: dict[str, str] = {}
        if access_token is not None:
            headers["Authorization"] = f"Bearer {access_token}"

        safe_url = mask_url(url, self._extra_secrets)
        with allure.step(f"WebSocket connect {safe_url}"):
            async with connect(url, additional_headers=headers) as connection:
                stream = AccountEventStream(
                    connection,
                    extra_secrets=self._extra_secrets,
                )
                try:
                    yield stream
                finally:
                    sanitized = mask_data(stream.received_events, self._extra_secrets)
                    allure.attach(
                        json.dumps(sanitized, ensure_ascii=False, indent=2),
                        name="WebSocket Events (masked)",
                        attachment_type=allure.attachment_type.JSON,
                    )
