import uuid
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.events import event_broker
from app.core.exceptions import AppError, ConflictError, NotFoundError, PermissionDeniedError
from app.db.models import (
    Account,
    AccountStatus,
    EntryDirection,
    LedgerEntry,
    OperationType,
    User,
    UserRole,
)
from app.schemas.accounts import (
    AccountCreateRequest,
    AccountResponse,
    DepositRequest,
    LedgerEntryResponse,
    LedgerPageResponse,
)
from app.services.idempotency import (
    acquire_idempotency_slot,
    compute_request_hash,
    save_idempotency_record,
)

_DEPOSIT_ENDPOINT = "POST:/api/v1/accounts/{id}/deposit"


def _assert_account_access(account: Account, current_user: User) -> None:
    if current_user.role != UserRole.ADMIN.value and account.owner_id != current_user.id:
        raise PermissionDeniedError(
            "You do not have access to this account.",
            code="account_access_denied",
        )


async def create_account(
    session: AsyncSession,
    *,
    current_user: User,
    payload: AccountCreateRequest,
) -> Account:
    account = Account(
        owner_id=current_user.id,
        currency=payload.currency.value,
        balance=Decimal("0.00"),
        status=AccountStatus.ACTIVE.value,
    )
    session.add(account)
    await session.commit()
    await session.refresh(account)
    return account


async def list_accounts(
    session: AsyncSession,
    *,
    current_user: User,
    owner_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Account]:
    stmt = select(Account).order_by(Account.created_at.asc(), Account.id.asc())
    if current_user.role == UserRole.ADMIN.value:
        if owner_id is not None:
            stmt = stmt.where(Account.owner_id == owner_id)
    else:
        if owner_id is not None and owner_id != current_user.id:
            raise PermissionDeniedError(
                "Regular users cannot list another user's accounts.",
                code="account_access_denied",
            )
        stmt = stmt.where(Account.owner_id == current_user.id)

    stmt = stmt.limit(limit).offset(offset)
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_account_for_user(
    session: AsyncSession,
    *,
    account_id: uuid.UUID,
    current_user: User,
) -> Account:
    account = (
        await session.execute(select(Account).where(Account.id == account_id))
    ).scalar_one_or_none()
    if account is None:
        raise NotFoundError("Account not found.", code="account_not_found")

    _assert_account_access(account, current_user)
    return account


async def deposit_to_account(
    session: AsyncSession,
    *,
    account_id: uuid.UUID,
    current_user: User,
    payload: DepositRequest,
    idempotency_key: str | None = None,
) -> tuple[AccountResponse, bool]:
    settings = get_settings()
    quantized_amount = payload.amount.quantize(Decimal("0.01"))
    request_hash: str | None = None

    try:
        if idempotency_key is not None:
            request_hash = compute_request_hash(
                {"account_id": str(account_id), "amount": f"{quantized_amount:.2f}"}
            )
            lookup = await acquire_idempotency_slot(
                session,
                user_id=current_user.id,
                endpoint=_DEPOSIT_ENDPOINT,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
            )
            if lookup.replayed and lookup.response_body is not None:
                await session.rollback()
                return AccountResponse.model_validate(lookup.response_body), True

        stmt = select(Account).where(Account.id == account_id).with_for_update()
        account = (await session.execute(stmt)).scalar_one_or_none()
        if account is None:
            raise NotFoundError("Account not found.", code="account_not_found")

        _assert_account_access(account, current_user)

        if account.status != AccountStatus.ACTIVE.value:
            raise ConflictError("Cannot deposit into a frozen account.", code="account_frozen")

        new_balance = (account.balance + quantized_amount).quantize(Decimal("0.01"))
        if new_balance > settings.max_account_balance:
            raise ConflictError(
                "Deposit exceeds maximum allowed account balance.",
                code="balance_limit_exceeded",
            )

        account.balance = new_balance

        entry = LedgerEntry(
            account_id=account.id,
            transfer_id=None,
            operation_type=OperationType.DEPOSIT.value,
            direction=EntryDirection.CREDIT.value,
            amount=quantized_amount,
            balance_after=new_balance,
        )
        session.add(entry)
        await session.flush()
        entry_id = entry.id
        await session.refresh(account)

        response_model = AccountResponse.model_validate(account)
        if idempotency_key is not None and request_hash is not None:
            save_idempotency_record(
                session,
                user_id=current_user.id,
                endpoint=_DEPOSIT_ENDPOINT,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                status_code=200,
                response_body=response_model.model_dump(mode="json"),
            )

        await session.commit()
    except AppError:
        await session.rollback()
        raise

    event_broker.publish(
        account.id,
        {
            "event": "account.deposited",
            "account_id": str(account.id),
            "currency": account.currency,
            "amount": f"{quantized_amount:.2f}",
            "balance_after": f"{new_balance:.2f}",
            "ledger_entry_id": entry_id,
        },
    )
    return response_model, False


async def update_account_status(
    session: AsyncSession,
    *,
    account_id: uuid.UUID,
    new_status: AccountStatus,
) -> Account:
    stmt = select(Account).where(Account.id == account_id).with_for_update()
    account = (await session.execute(stmt)).scalar_one_or_none()
    if account is None:
        await session.rollback()
        raise NotFoundError("Account not found.", code="account_not_found")

    account.status = new_status.value
    await session.commit()
    await session.refresh(account)

    event_broker.publish(
        account.id,
        {
            "event": "account.status_changed",
            "account_id": str(account.id),
            "status": account.status,
            "balance": f"{account.balance:.2f}",
        },
    )
    return account


async def get_account_ledger(
    session: AsyncSession,
    *,
    account_id: uuid.UUID,
    current_user: User,
    limit: int = 50,
    offset: int = 0,
) -> LedgerPageResponse:
    await get_account_for_user(session, account_id=account_id, current_user=current_user)

    # Single-statement query reads both total count and page slice from the exact same
    # PostgreSQL statement MVCC snapshot, preventing torn pagination counts under load.
    total_subq = (
        select(func.count(LedgerEntry.id))
        .where(LedgerEntry.account_id == account_id)
        .scalar_subquery()
    )
    rows = (
        await session.execute(
            select(LedgerEntry, total_subq)
            .where(LedgerEntry.account_id == account_id)
            .order_by(LedgerEntry.id.asc())
            .limit(limit)
            .offset(offset)
        )
    ).all()

    if rows:
        total = int(rows[0][1])
        entries = [row[0] for row in rows]
    else:
        total = int((await session.execute(select(total_subq))).scalar_one())
        entries = []

    return LedgerPageResponse(
        account_id=account_id,
        total=total,
        limit=limit,
        offset=offset,
        items=[LedgerEntryResponse.model_validate(item) for item in entries],
    )
