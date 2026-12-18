import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.api.deps import (
    AdminUserDep,
    CurrentUserDep,
    DbSessionDep,
    OptionalIdempotencyKeyDep,
)
from app.schemas.accounts import (
    AccountCreateRequest,
    AccountResponse,
    AccountStatusUpdateRequest,
    DepositRequest,
    LedgerPageResponse,
)
from app.schemas.common import ErrorResponse
from app.services import account_service

router = APIRouter(prefix="/accounts", tags=["Accounts"])


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=AccountResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
    },
)
async def create_account(
    payload: AccountCreateRequest,
    session: DbSessionDep,
    current_user: CurrentUserDep,
) -> AccountResponse:
    account = await account_service.create_account(
        session,
        current_user=current_user,
        payload=payload,
    )
    return AccountResponse.model_validate(account)


@router.get(
    "",
    response_model=list[AccountResponse],
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
    },
)
async def list_accounts(
    session: DbSessionDep,
    current_user: CurrentUserDep,
    owner_id: Annotated[uuid.UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[AccountResponse]:
    accounts = await account_service.list_accounts(
        session,
        current_user=current_user,
        owner_id=owner_id,
        limit=limit,
        offset=offset,
    )
    return [AccountResponse.model_validate(acc) for acc in accounts]


@router.get(
    "/{account_id}",
    response_model=AccountResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
    },
)
async def get_account(
    account_id: uuid.UUID,
    session: DbSessionDep,
    current_user: CurrentUserDep,
) -> AccountResponse:
    account = await account_service.get_account_for_user(
        session,
        account_id=account_id,
        current_user=current_user,
    )
    return AccountResponse.model_validate(account)


@router.post(
    "/{account_id}/deposit",
    response_model=AccountResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse, "description": "Account frozen or idempotency conflict"},
    },
)
async def deposit(
    account_id: uuid.UUID,
    payload: DepositRequest,
    response: Response,
    session: DbSessionDep,
    current_user: CurrentUserDep,
    idempotency_key: OptionalIdempotencyKeyDep = None,
) -> AccountResponse:
    account_resp, replayed = await account_service.deposit_to_account(
        session,
        account_id=account_id,
        current_user=current_user,
        payload=payload,
        idempotency_key=idempotency_key,
    )
    if replayed:
        response.headers["X-Idempotent-Replayed"] = "true"
    return account_resp


@router.patch(
    "/{account_id}/status",
    response_model=AccountResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
    },
)
async def update_status(
    account_id: uuid.UUID,
    payload: AccountStatusUpdateRequest,
    session: DbSessionDep,
    _admin: AdminUserDep,
) -> AccountResponse:
    account = await account_service.update_account_status(
        session,
        account_id=account_id,
        new_status=payload.status,
    )
    return AccountResponse.model_validate(account)


@router.get(
    "/{account_id}/ledger",
    response_model=LedgerPageResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
    },
)
async def get_ledger(
    account_id: uuid.UUID,
    session: DbSessionDep,
    current_user: CurrentUserDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> LedgerPageResponse:
    return await account_service.get_account_ledger(
        session,
        account_id=account_id,
        current_user=current_user,
        limit=limit,
        offset=offset,
    )
