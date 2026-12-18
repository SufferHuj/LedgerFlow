from fastapi import APIRouter
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api.deps import DbSessionDep
from app.config import get_settings
from app.core.exceptions import ServiceUnavailableError
from app.schemas.common import ErrorResponse, HealthResponse

router = APIRouter(tags=["Health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    responses={503: {"model": ErrorResponse, "description": "Database is unreachable"}},
)
async def health_check(session: DbSessionDep) -> HealthResponse:
    settings = get_settings()
    try:
        await session.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError) as exc:
        raise ServiceUnavailableError("Database connectivity check failed.") from exc

    return HealthResponse(
        status="ok",
        database="connected",
        version=settings.app_version,
    )
