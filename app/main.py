from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI

from app.api.v1 import accounts, auth, health, transfers, ws
from app.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.db.base import Base
from app.db.session import AsyncSessionLocal, engine
from app.schemas.common import ErrorResponse
from app.services.auth_service import ensure_bootstrap_admin


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as session:
        await ensure_bootstrap_admin(session)

    yield
    await engine.dispose()


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Async multi-currency ledger & transfers service with double-entry accounting, "
            "row-level locking, idempotency protection, and WebSocket account streams."
        ),
        lifespan=lifespan,
        responses={
            400: {"model": ErrorResponse, "description": "Bad request or malformed payload"},
        },
    )
    register_exception_handlers(application)

    application.include_router(health.router)

    v1_router = APIRouter(prefix="/api/v1")
    v1_router.include_router(auth.router)
    v1_router.include_router(accounts.router)
    v1_router.include_router(transfers.router)
    v1_router.include_router(ws.router)
    application.include_router(v1_router)

    return application


app = create_app()
