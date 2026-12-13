import asyncio

from sqlalchemy.engine import Connection

from alembic import context
from app.core.config import get_settings
from app.core.database import make_engine
from app.models import auth as auth_models
from app.models.environment import EnvironmentalDataset
from app.models.geospatial import GeoDataset
from app.models.risk import RiskSnapshot

assert (
    auth_models.User.metadata
    is EnvironmentalDataset.metadata
    is GeoDataset.metadata
    is RiskSnapshot.metadata
)


def include_object(obj, name, kind, reflected, compare_to):
    # Restrict autogenerate to application-owned metadata. Existing unmanaged
    # tables (including PostGIS objects) require an explicit reviewed migration.
    return not (reflected and compare_to is None)


def run(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=EnvironmentalDataset.metadata,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    settings = get_settings()
    try:
        target = settings.migration_database_url()
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None

    engine = make_engine(settings, target, migrations=True)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(run)
    except Exception as exc:
        # Keep driver strings, database identities and SQL parameters out of CLI output.
        raise SystemExit(
            f"Alembic failed ({type(exc).__name__}). Check the migration and isolated target."
        ) from None
    finally:
        await engine.dispose()


if context.is_offline_mode():
    context.configure(
        dialect_name="postgresql", target_metadata=EnvironmentalDataset.metadata, literal_binds=True
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(run_online())
