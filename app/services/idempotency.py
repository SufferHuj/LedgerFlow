import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError
from app.db.models import IdempotencyRecord


@dataclass(frozen=True, slots=True)
class IdempotencyLookup:
    replayed: bool
    status_code: int | None = None
    response_body: dict[str, Any] | None = None


def compute_request_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _advisory_lock_id(user_id: uuid.UUID, endpoint: str, idempotency_key: str) -> int:
    namespace = f"{user_id}:{endpoint}:{idempotency_key}"
    digest = hashlib.sha256(namespace.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], byteorder="big", signed=True)


async def acquire_idempotency_slot(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    endpoint: str,
    idempotency_key: str,
    request_hash: str,
) -> IdempotencyLookup:
    lock_id = _advisory_lock_id(user_id, endpoint, idempotency_key)
    await session.execute(
        text("SELECT pg_advisory_xact_lock(:lock_id)"),
        {"lock_id": lock_id},
    )

    stmt = select(IdempotencyRecord).where(
        IdempotencyRecord.user_id == user_id,
        IdempotencyRecord.endpoint == endpoint,
        IdempotencyRecord.idempotency_key == idempotency_key,
    )
    existing = (await session.execute(stmt)).scalar_one_or_none()
    if existing is None:
        return IdempotencyLookup(replayed=False)

    if existing.request_hash != request_hash:
        raise ConflictError(
            "Idempotency-Key has already been used with different request parameters.",
            code="idempotency_key_conflict",
        )

    return IdempotencyLookup(
        replayed=True,
        status_code=existing.status_code,
        response_body=existing.response_body,
    )


def save_idempotency_record(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    endpoint: str,
    idempotency_key: str,
    request_hash: str,
    status_code: int,
    response_body: dict[str, Any],
) -> None:
    record = IdempotencyRecord(
        user_id=user_id,
        endpoint=endpoint,
        idempotency_key=idempotency_key,
        request_hash=request_hash,
        status_code=status_code,
        response_body=response_body,
    )
    session.add(record)
