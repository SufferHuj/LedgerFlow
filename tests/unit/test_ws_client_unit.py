import asyncio
import json
from typing import Any

import pytest

from framework.ws import AccountEventStream


class _StubWS:
    def __init__(self, frames: list[str]) -> None:
        self._q: asyncio.Queue[str] = asyncio.Queue()
        for f in frames:
            self._q.put_nowait(f)
        self.sent: list[str] = []

    async def recv(self) -> str:
        return await self._q.get()

    async def send(self, message: str) -> None:
        self.sent.append(message)


@pytest.mark.unit
async def test_ws_stream_out_of_order_buffering_and_timeout_masking() -> None:
    conn: Any = _StubWS(
        [
            json.dumps({"event": "subscribed", "balance": "0.00"}),
            json.dumps({"event": "account.deposited", "amount": "100.00"}),
            json.dumps({"event": "transfer.debit", "amount": "40.00"}),
        ]
    )
    stream = AccountEventStream(conn)

    assert (await stream.wait_for("transfer.debit", wait_seconds=1.0))["amount"] == "40.00"
    assert (await stream.next_event(wait_seconds=1.0))["event"] == "subscribed"
    assert (await stream.wait_for("account.deposited", wait_seconds=1.0))["amount"] == "100.00"

    await stream.send_text("ping")
    assert conn.sent == ["ping"]

    secret_conn: Any = _StubWS([json.dumps({"event": "x", "access_token": "raw_ws_secret"})])
    with pytest.raises(TimeoutError) as exc:
        await AccountEventStream(secret_conn).wait_for("missing", wait_seconds=0.05)
    assert "raw_ws_secret" not in str(exc.value) and "***REDACTED***" in str(exc.value)

    bad_conn: Any = _StubWS([json.dumps(["not-a-dict"])])
    with pytest.raises(AssertionError, match="Expected JSON object"):
        await AccountEventStream(bad_conn).next_event(wait_seconds=0.5)
