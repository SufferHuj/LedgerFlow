import asyncio
import json
from typing import Any

import pytest

from framework.ws.client import AccountEventStream


class _FakeWSConnection:
    def __init__(self, frames: list[str]) -> None:
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        for frame in frames:
            self._queue.put_nowait(frame)
        self.sent: list[str] = []
        self.close_code: int | None = None

    async def recv(self) -> str:
        return await self._queue.get()

    async def send(self, message: str) -> None:
        self.sent.append(message)


@pytest.mark.unit
async def test_account_event_stream_buffers_out_of_order_events() -> None:
    fake_conn: Any = _FakeWSConnection(
        [
            json.dumps({"event": "subscribed", "balance": "0.00"}),
            json.dumps({"event": "account.deposited", "amount": "100.00"}),
            json.dumps({"event": "transfer.debit", "amount": "40.00"}),
        ]
    )
    stream = AccountEventStream(fake_conn)

    debit = await stream.wait_for_event("transfer.debit", wait_seconds=1.0)
    assert debit["amount"] == "40.00"

    # Previously buffered events must remain retrievable in order
    sub = await stream.next_event(wait_seconds=1.0)
    dep = await stream.wait_for_event("account.deposited", wait_seconds=1.0)
    assert sub["event"] == "subscribed"
    assert dep["amount"] == "100.00"

    await stream.send_text("ping")
    assert fake_conn.sent == ["ping"]


@pytest.mark.unit
async def test_account_event_stream_redacts_secrets_on_timeout_and_rejects_non_dict() -> None:
    fake_conn: Any = _FakeWSConnection(
        [json.dumps({"event": "other", "access_token": "raw_buffered_secret_val"})]
    )
    stream = AccountEventStream(fake_conn)

    with pytest.raises(TimeoutError) as exc_info:
        await stream.wait_for_event("never_arrives", wait_seconds=0.05)
    assert "raw_buffered_secret_val" not in str(exc_info.value)
    assert "***REDACTED***" in str(exc_info.value)

    bad_conn: Any = _FakeWSConnection([json.dumps(["not", "an", "object"])])
    bad_stream = AccountEventStream(bad_conn)
    with pytest.raises(AssertionError, match="Expected JSON object"):
        await bad_stream.next_event(wait_seconds=0.5)
