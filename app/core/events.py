import asyncio
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Any


class AccountEventBroker:
    """In-process pub/sub broker for real-time account events delivered over WebSockets.

    Events must be published strictly after database transaction commit.
    """

    def __init__(self, queue_maxsize: int = 256) -> None:
        self._queue_maxsize = queue_maxsize
        self._subscribers: dict[uuid.UUID, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)

    @asynccontextmanager
    async def subscribe(
        self,
        account_id: uuid.UUID,
    ) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._queue_maxsize)
        self._subscribers[account_id].add(queue)
        try:
            yield queue
        finally:
            subscribers = self._subscribers.get(account_id)
            if subscribers is not None:
                subscribers.discard(queue)
                if not subscribers:
                    self._subscribers.pop(account_id, None)

    def publish(self, account_id: uuid.UUID, event: dict[str, Any]) -> None:
        subscribers = list(self._subscribers.get(account_id, ()))
        for queue in subscribers:
            if queue.full():
                with suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            with suppress(asyncio.QueueFull):
                queue.put_nowait(event)


event_broker = AccountEventBroker()
