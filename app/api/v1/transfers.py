import uuid

from fastapi import APIRouter, Response, status

from app.api.deps import CurrentUserDep, DbSessionDep, RequiredIdempotencyKeyDep
from app.schemas.common import ErrorResponse
from app.schemas.transfers import TransferCreateRequest, TransferResponse
from app.services import transfer_service

router = APIRouter(prefix="/transfers", tags=["Transfers"])


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=TransferResponse,
    responses={
        200: {
            "model": TransferResponse,
            "description": "Idempotent replay of a previously executed transfer",
        },
        400: {"model": ErrorResponse, "description": "Currency mismatch"},
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse, "description": "Not owner of source account"},
        404: {"model": ErrorResponse, "description": "Source or destination account not found"},
        409: {
            "model": ErrorResponse,
            "description": "Insufficient funds, frozen account, or Idempotency-Key conflict",
        },
    },
)
async def create_transfer(
    payload: TransferCreateRequest,
    response: Response,
    session: DbSessionDep,
    current_user: CurrentUserDep,
    idempotency_key: RequiredIdempotencyKeyDep,
) -> TransferResponse:
    transfer_resp, replayed = await transfer_service.create_transfer(
        session,
        current_user=current_user,
        payload=payload,
        idempotency_key=idempotency_key,
    )
    if replayed:
        response.status_code = status.HTTP_200_OK
        response.headers["X-Idempotent-Replayed"] = "true"
    return transfer_resp


@router.get(
    "/{transfer_id}",
    response_model=TransferResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
    },
)
async def get_transfer(
    transfer_id: uuid.UUID,
    session: DbSessionDep,
    current_user: CurrentUserDep,
) -> TransferResponse:
    transfer = await transfer_service.get_transfer_for_user(
        session,
        transfer_id=transfer_id,
        current_user=current_user,
    )
    return TransferResponse.model_validate(transfer)
