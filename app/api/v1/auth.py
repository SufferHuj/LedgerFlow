from fastapi import APIRouter, status

from app.api.deps import CurrentUserDep, DbSessionDep
from app.schemas.auth import (
    LoginRequest,
    RefreshTokenRequest,
    RegisterRequest,
    TokenPairResponse,
    UserResponse,
)
from app.schemas.common import ErrorResponse
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["Auth"])


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    response_model=UserResponse,
    responses={
        409: {"model": ErrorResponse, "description": "Email already registered"},
    },
)
async def register(payload: RegisterRequest, session: DbSessionDep) -> UserResponse:
    user = await auth_service.register_user(session, payload)
    return UserResponse.model_validate(user)


@router.post(
    "/login",
    response_model=TokenPairResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Invalid credentials"},
        403: {"model": ErrorResponse, "description": "User deactivated"},
    },
)
async def login(payload: LoginRequest, session: DbSessionDep) -> TokenPairResponse:
    return await auth_service.authenticate_user(session, payload)


@router.post(
    "/refresh",
    response_model=TokenPairResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Invalid, expired, or reused refresh token"},
        403: {"model": ErrorResponse, "description": "User deactivated"},
    },
)
async def refresh_tokens(
    payload: RefreshTokenRequest,
    session: DbSessionDep,
) -> TokenPairResponse:
    return await auth_service.refresh_user_tokens(session, payload.refresh_token)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {"model": ErrorResponse, "description": "Invalid or already revoked refresh token"},
    },
)
async def logout(
    payload: RefreshTokenRequest,
    session: DbSessionDep,
) -> None:
    await auth_service.revoke_refresh_token(session, payload.refresh_token)


@router.get(
    "/me",
    response_model=UserResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Missing or invalid access token"},
        403: {"model": ErrorResponse, "description": "User deactivated"},
    },
)
async def get_me(current_user: CurrentUserDep) -> UserResponse:
    return UserResponse.model_validate(current_user)
