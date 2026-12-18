import asyncio
import uuid
from contextlib import suppress

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status
from sqlalchemy import select

from app.core.events import event_broker
from app.core.exceptions import AuthenticationError
from app.core.security import decode_token
from app.db.models import Account, User, UserRole
from app.db.session import AsyncSessionLocal

router = APIRouter(tags=["WebSocket"])


def _extract_ws_bearer_token(websocket: WebSocket) -> str | None:
    auth_header = websocket.headers.get("authorization")
    if auth_header:
        parts = auth_header.split(" ", maxsplit=1)
        if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
            return parts[1].strip()
    query_token = websocket.query_params.get("token")
    if query_token and query_token.strip():
        return query_token.strip()
    return None


@router.websocket("/ws/accounts/{account_id}")
async def account_events_ws(websocket: WebSocket, account_id: uuid.UUID) -> None:
    await websocket.accept()

    token = _extract_ws_bearer_token(websocket)
    if token is None:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Missing token")
        return

    try:
        token_data = decode_token(token, expected_type="access")
    except AuthenticationError:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Invalid token")
        return

    # Subscribe before reading the snapshot from PostgreSQL so no concurrent post-commit
    # events are lost between initial snapshot read and event streaming.
    async with event_broker.subscribe(account_id) as queue:
        async with AsyncSessionLocal() as session:
            user = (
                await session.execute(select(User).where(User.id == token_data.user_id))
            ).scalar_one_or_none()
            if user is None or not user.is_active:
                await websocket.close(
                    code=status.WS_1008_POLICY_VIOLATION,
                    reason="User unauthorized",
                )
                return

            account = (
                await session.execute(select(Account).where(Account.id == account_id))
            ).scalar_one_or_none()
            if account is None:
                await websocket.close(
                    code=status.WS_1008_POLICY_VIOLATION,
                    reason="Account unavailable",
                )
                return

            if user.role != UserRole.ADMIN.value and account.owner_id != user.id:
                await websocket.close(
                    code=status.WS_1008_POLICY_VIOLATION,
                    reason="Forbidden account access",
                )
                return

            snapshot = {
                "event": "subscribed",
                "account_id": str(account.id),
                "currency": account.currency,
                "balance": f"{account.balance:.2f}",
                "status": account.status,
            }

        await websocket.send_json(snapshot)

        async def _sender() -> None:
            while True:
                event = await queue.get()
                await websocket.send_json(event)

        async def _receiver() -> None:
            while True:
                message = await websocket.receive_text()
                if message.strip().lower() == "ping":
                    await websocket.send_json({"event": "pong", "account_id": str(account_id)})

        sender_task = asyncio.create_task(_sender())
        receiver_task = asyncio.create_task(_receiver())
        try:
            _done, pending = await asyncio.wait(
                {sender_task, receiver_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
                with suppress(asyncio.CancelledError, WebSocketDisconnect):
                    await task
        except WebSocketDisconnect:
            pass
        finally:
            for task in (sender_task, receiver_task):
                if not task.done():
                    task.cancel()
                    with suppress(asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
                        await task
