import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.events import event_broker
from app.core.exceptions import (
    AppError,
    BadRequestError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
)
from app.db.models import (
    Account,
    AccountStatus,
    EntryDirection,
    LedgerEntry,
    OperationType,
    Transfer,
    User,
    UserRole,
)
from app.schemas.transfers import TransferCreateRequest, TransferResponse
from app.services.idempotency import (
    acquire_idempotency_slot,
    compute_request_hash,
    save_idempotency_record,
)

_TRANSFERS_ENDPOINT = "POST:/api/v1/transfers"


async def create_transfer(
    session: AsyncSession,
    *,
    current_user: User,
    payload: TransferCreateRequest,
    idempotency_key: str,
) -> tuple[TransferResponse, bool]:
    settings = get_settings()
    quantized_amount = payload.amount.quantize(Decimal("0.01"))
    # Preserve exact distinction between None (null) and "" in canonical request hash
    request_hash = compute_request_hash(
        {
            "from_account_id": str(payload.from_account_id),
            "to_account_id": str(payload.to_account_id),
            "amount": f"{quantized_amount:.2f}",
            "description": payload.description,
        }
    )

    try:
        lookup = await acquire_idempotency_slot(
            session,
            user_id=current_user.id,
            endpoint=_TRANSFERS_ENDPOINT,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        if lookup.replayed and lookup.response_body is not None:
            await session.rollback()
            return TransferResponse.model_validate(lookup.response_body), True

        # Lock both accounts in deterministic ascending ID order to eliminate deadlocks
        # during simultaneous opposite transfers (A -> B and B -> A).
        lock_stmt = (
            select(Account)
            .where(Account.id.in_([payload.from_account_id, payload.to_account_id]))
            .order_by(Account.id.asc())
            .with_for_update()
        )
        locked_accounts = {
            acc.id: acc for acc in (await session.execute(lock_stmt)).scalars().all()
        }

        from_account = locked_accounts.get(payload.from_account_id)
        if from_account is None:
            raise NotFoundError("Source account not found.", code="source_account_not_found")

        if current_user.role != UserRole.ADMIN.value and from_account.owner_id != current_user.id:
            raise PermissionDeniedError(
                "You do not have permission to debit this account.",
                code="source_account_forbidden",
            )

        to_account = locked_accounts.get(payload.to_account_id)
        if to_account is None:
            raise NotFoundError(
                "Destination account not found.",
                code="destination_account_not_found",
            )

        if from_account.currency != to_account.currency:
            raise BadRequestError(
                "Cross-currency transfers are not supported without conversion.",
                code="currency_mismatch",
            )

        if (
            from_account.status != AccountStatus.ACTIVE.value
            or to_account.status != AccountStatus.ACTIVE.value
        ):
            raise ConflictError(
                "Transfers involving frozen accounts are not allowed.",
                code="account_frozen",
            )

        if from_account.balance < quantized_amount:
            raise ConflictError(
                "Insufficient funds on source account.",
                code="insufficient_funds",
            )

        sender_balance_after = (from_account.balance - quantized_amount).quantize(Decimal("0.01"))
        receiver_balance_after = (to_account.balance + quantized_amount).quantize(Decimal("0.01"))
        if receiver_balance_after > settings.max_account_balance:
            raise ConflictError(
                "Transfer exceeds maximum allowed destination account balance.",
                code="balance_limit_exceeded",
            )

        from_account.balance = sender_balance_after
        to_account.balance = receiver_balance_after

        transfer = Transfer(
            from_account_id=from_account.id,
            to_account_id=to_account.id,
            amount=quantized_amount,
            currency=from_account.currency,
            idempotency_key=idempotency_key,
            description=payload.description,
            initiated_by=current_user.id,
        )
        session.add(transfer)
        await session.flush()

        debit_entry = LedgerEntry(
            account_id=from_account.id,
            transfer_id=transfer.id,
            operation_type=OperationType.TRANSFER.value,
            direction=EntryDirection.DEBIT.value,
            amount=quantized_amount,
            balance_after=sender_balance_after,
        )
        credit_entry = LedgerEntry(
            account_id=to_account.id,
            transfer_id=transfer.id,
            operation_type=OperationType.TRANSFER.value,
            direction=EntryDirection.CREDIT.value,
            amount=quantized_amount,
            balance_after=receiver_balance_after,
        )
        session.add_all([debit_entry, credit_entry])
        await session.flush()
        debit_entry_id = debit_entry.id
        credit_entry_id = credit_entry.id
        await session.refresh(transfer)

        response_model = TransferResponse.model_validate(transfer)
        save_idempotency_record(
            session,
            user_id=current_user.id,
            endpoint=_TRANSFERS_ENDPOINT,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            status_code=201,
            response_body=response_model.model_dump(mode="json"),
        )

        await session.commit()
    except AppError:
        await session.rollback()
        raise

    event_broker.publish(
        from_account.id,
        {
            "event": "transfer.debit",
            "transfer_id": str(transfer.id),
            "account_id": str(from_account.id),
            "counterparty_account_id": str(to_account.id),
            "currency": transfer.currency,
            "amount": f"{quantized_amount:.2f}",
            "balance_after": f"{sender_balance_after:.2f}",
            "ledger_entry_id": debit_entry_id,
        },
    )
    event_broker.publish(
        to_account.id,
        {
            "event": "transfer.credit",
            "transfer_id": str(transfer.id),
            "account_id": str(to_account.id),
            "counterparty_account_id": str(from_account.id),
            "currency": transfer.currency,
            "amount": f"{quantized_amount:.2f}",
            "balance_after": f"{receiver_balance_after:.2f}",
            "ledger_entry_id": credit_entry_id,
        },
    )
    return response_model, False


async def get_transfer_for_user(
    session: AsyncSession,
    *,
    transfer_id: uuid.UUID,
    current_user: User,
) -> Transfer:
    transfer = (
        await session.execute(select(Transfer).where(Transfer.id == transfer_id))
    ).scalar_one_or_none()
    if transfer is None:
        raise NotFoundError("Transfer not found.", code="transfer_not_found")

    if current_user.role != UserRole.ADMIN.value:
        involved_accounts = (
            (
                await session.execute(
                    select(Account.owner_id).where(
                        Account.id.in_([transfer.from_account_id, transfer.to_account_id])
                    )
                )
            )
            .scalars()
            .all()
        )
        if current_user.id not in involved_accounts:
            raise PermissionDeniedError(
                "You do not have permission to view this transfer.",
                code="transfer_access_denied",
            )

    return transfer
