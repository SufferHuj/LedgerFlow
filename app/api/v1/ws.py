import asyncio
import time
import uuid
from contextlib import suppress

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status
from sqlalchemy import func, select

from app.core.events import SubscriptionLimitError, event_broker
from app.core.exceptions import AuthenticationError
from app.core.security import decode_token
from app.db.models import Account, LedgerEntry, User, UserRole
from app.db.session import AsyncSessionLocal

router = APIRouter(tags=["WebSocket"])

_MAX_WS_MESSAGE_CHARS = 1024


def _extract_ws_header_bearer_token(websocket: WebSocket) -> str | None:
    auth_header = websocket.headers.get("authorization")
    if not auth_header:
        return None
    parts = auth_header.split(" ", maxsplit=1)
    if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
        return parts[1].strip()
    return None


@router.websocket("/ws/accounts/{account_id}")
async def account_events_ws(websocket: WebSocket, account_id: uuid.UUID) -> None:
    await websocket.accept()

    # Reject query-string tokens explicitly so JWTs are never transmitted via logged URLs
    if websocket.query_params.get("token"):
        await websocket.close(
            code=status.WS_1008_POLICY_VIOLATION,
            reason="Query token forbidden; use Authorization header",
        )
        return

    token = _extract_ws_header_bearer_token(websocket)
    if token is None:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Missing token")
        return

    try:
        token_data = decode_token(token, expected_type="access")
    except AuthenticationError:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Invalid token")
        return

    remaining_ttl = token_data.exp - time.time()
    if remaining_ttl <= 0:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Token expired")
        return

    # Verify user status and account ownership BEFORE registering a broker subscription queue
    async with AsyncSessionLocal() as auth_session:
        user = (
            await auth_session.execute(select(User).where(User.id == token_data.user_id))
        ).scalar_one_or_none()
        if user is None or not user.is_active:
            await websocket.close(
                code=status.WS_1008_POLICY_VIOLATION,
                reason="User unauthorized",
            )
            return

        account_check = (
            await auth_session.execute(select(Account).where(Account.id == account_id))
        ).scalar_one_or_none()
        if account_check is None:
            await websocket.close(
                code=status.WS_1008_POLICY_VIOLATION,
                reason="Account unavailable",
            )
            return

        if user.role != UserRole.ADMIN.value and account_check.owner_id != user.id:
            await websocket.close(
                code=status.WS_1008_POLICY_VIOLATION,
                reason="Forbidden account access",
            )
            return

    try:
        async with event_broker.subscribe(account_id) as queue:
            # Atomic single-query read of account balance + max ledger entry watermark
            # after subscribing so we neither miss nor duplicate concurrent post-commit events.
            async with AsyncSessionLocal() as snap_session:
                max_entry_subq = (
                    select(func.coalesce(func.max(LedgerEntry.id), 0))
                    .where(LedgerEntry.account_id == account_id)
                    .scalar_subquery()
                )
                row = (
                    await snap_session.execute(
                        select(Account, max_entry_subq).where(Account.id == account_id)
                    )
                ).one_or_none()
                if row is None:
                    await websocket.close(
                        code=status.WS_1008_POLICY_VIOLATION,
                        reason="Account unavailable",
                    )
                    return

                account, snapshot_entry_id = row[0], int(row[1])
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
                    entry_id = event.get("ledger_entry_id")
                    if isinstance(entry_id, int) and entry_id <= snapshot_entry_id:
                        continue
                    await websocket.send_json(event)

            async def _receiver() -> None:
                while True:
                    message = await websocket.receive_text()
                    if len(message) > _MAX_WS_MESSAGE_CHARS:
                        await websocket.close(
                            code=status.WS_1009_MESSAGE_TOO_BIG,
                            reason="Frame too large",
                        )
                        return
                    if message.strip().lower() == "ping":
                        await websocket.send_json({"event": "pong", "account_id": str(account_id)})

            async def _token_expiry_watchdog() -> None:
                await asyncio.sleep(max(0.1, token_data.exp - time.time()))
                await websocket.close(
                    code=status.WS_1008_POLICY_VIOLATION,
                    reason="Token expired",
                )

            tasks = {
                asyncio.create_task(_sender()),
                asyncio.create_task(_receiver()),
                asyncio.create_task(_token_expiry_watchdog()),
            }
            try:
                done, pending = await asyncio.wait(
                    tasks,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for done_task in done:
                    with suppress(asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
                        done_task.result()
                for pending_task in pending:
                    pending_task.cancel()
                    with suppress(asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
                        await pending_task
            except WebSocketDisconnect:
                pass
            finally:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                        with suppress(asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
                            await task
    except SubscriptionLimitError:
        await websocket.close(
            code=status.WS_1008_POLICY_VIOLATION,
            reason="Too many subscriptions",
        )
