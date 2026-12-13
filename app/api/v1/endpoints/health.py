import asyncio
import logging
from typing import Annotated, Literal

from fastapi import Depends, Request
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import unavailable

logger = logging.getLogger("econav.readiness")


class Health(BaseModel):
    status: Literal["healthy", "ready"]
    service: str
    version: str


def health(request: Request) -> Health:
    settings = request.app.state.settings
    return Health(status="healthy", service=settings.SERVICE_NAME, version=settings.VERSION)


async def check_database(session: AsyncSession) -> bool:
    async with session.begin():
        await session.execute(text("SET TRANSACTION READ ONLY"))
        ping = await session.scalar(text("SELECT 1"))
        postgis = await session.scalar(text("SELECT PostGIS_Version()"))
        return ping == 1 and bool(postgis)


async def ready(request: Request, session: Annotated[AsyncSession, Depends(get_db)]) -> Health:
    try:
        async with asyncio.timeout(request.app.state.settings.DB_READINESS_TIMEOUT):
            available = await check_database(session)
            redis = request.app.state.redis
            if redis is not None:
                await redis.ping()
    except Exception as exc:
        logger.warning(
            "dependency_check_failed",
            extra={
                "fields": {
                    "request_id": request.state.request_id,
                    "exception_type": type(exc).__name__,
                }
            },
        )
        raise unavailable() from None
    if not available:
        raise unavailable()
    return health(request).model_copy(update={"status": "ready"})
