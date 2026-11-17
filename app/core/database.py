from collections.abc import AsyncGenerator

from sqlalchemy import MetaData
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings

# ---------- Constraint naming convention ----------
# Alembic migrations me constraints ke naam predictable rahein,
# warna autogenerate/downgrade me unnamed constraints pe dikkat aati hai.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Saare models isi se inherit karenge. Alembic isi ka metadata dekhta hai."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


# ---------- Engine (poore app me sirf ek) ----------
# Neon ka pooler (pgbouncer) prepared statements ke saath issue de sakta hai,
# isliye asyncpg ka statement cache band rakha hai.
_connect_args = {
    **settings.db_connect_args,
    "statement_cache_size": 0,
    "prepared_statement_cache_size": 0,
}

engine = create_async_engine(
    settings.async_database_url,
    connect_args=_connect_args,
    echo=(settings.ENVIRONMENT == "dev"),  # dev me SQL logs dikhenge
    pool_pre_ping=True,   # Neon idle connections todta hai, use se pehle check
    pool_size=5,          # free tier hai, chhota rakha
    max_overflow=5,
    pool_recycle=300,     # 5 min se purane connections recycle
    pool_timeout=30,
)

# ---------- Session factory ----------
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,  # async me commit ke baad attributes expire hone se error aata hai
    autoflush=False,
)


# ---------- FastAPI dependency ----------
async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """
    Har request ko ek session deta hai, kaam ke baad band karta hai.
    Commit yahan NAHI hota, wo service layer decide karegi.
    Exception aaye to rollback.
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


# ---------- Shutdown helper ----------
async def dispose_engine() -> None:
    """App band hote time saare connections cleanly band karne ke liye."""
    await engine.dispose()