import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request, Response

from app.api.v1 import accounts, auth, health, transfers, ws
from app.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.db.base import Base
from app.db.session import AsyncSessionLocal, engine
from app.schemas.common import ErrorResponse
from app.services.auth_service import ensure_bootstrap_admin

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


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
            500: {"model": ErrorResponse, "description": "Internal server error"},
        },
    )
    register_exception_handlers(application)

    @application.middleware("http")
    async def security_and_correlation_headers(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        incoming_id = request.headers.get("X-Request-Id", "")
        request_id = (
            incoming_id if _SAFE_REQUEST_ID_RE.fullmatch(incoming_id) else str(uuid.uuid4())
        )
        request.state.request_id = request_id

        response = await call_next(request)
        response.headers["X-Request-Id"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    application.include_router(health.router)

    v1_router = APIRouter(prefix="/api/v1")
    v1_router.include_router(auth.router)
    v1_router.include_router(accounts.router)
    v1_router.include_router(transfers.router)
    v1_router.include_router(ws.router)
    application.include_router(v1_router)

    return application


app = create_app()
