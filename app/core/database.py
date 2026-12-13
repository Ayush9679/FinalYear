import ssl
from collections.abc import AsyncIterator

import certifi
from fastapi import Request
from sqlalchemy import MetaData
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool

from app.core.config import Settings, is_pooled


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


def make_engine(settings: Settings, url: URL, *, migrations: bool = False) -> AsyncEngine:
    ssl_context = (
        False
        if url.query.get("sslmode") == "disable"
        else ssl.create_default_context(cafile=certifi.where())
    )
    pooled = is_pooled(url)
    pool_options = (
        {"poolclass": NullPool}
        if pooled or migrations
        else {
            "pool_pre_ping": True,
            "pool_size": settings.DB_POOL_SIZE,
            "max_overflow": settings.DB_MAX_OVERFLOW,
            "pool_timeout": settings.DB_POOL_TIMEOUT,
            "pool_recycle": settings.DB_POOL_RECYCLE,
        }
    )
    # Neon tracks protocol-level prepared statements on its pooled endpoints.
    return create_async_engine(
        url.set(drivername="postgresql+asyncpg", query={}),
        connect_args={"ssl": ssl_context, "timeout": settings.DB_CONNECT_TIMEOUT},
        hide_parameters=True,
        **pool_options,
    )


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessions() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
