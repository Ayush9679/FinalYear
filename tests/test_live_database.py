import os

import pytest
from sqlalchemy import text

from app.core.config import get_settings
from app.core.database import make_engine
from app.main import create_app

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.getenv("ECONAV_LIVE_DB_TESTS") != "1", reason="Read-only live checks are opt-in"
    ),
]


async def test_live_readiness(client_for):
    settings = get_settings().model_copy(update={"ENVIRONMENT": "testing"})
    async with client_for(create_app(settings)) as client:
        assert (await client.get("/ready")).status_code == 200


async def test_live_postgis():
    settings = get_settings()
    engine = make_engine(settings, settings.isolated_database_url())
    try:
        async with engine.begin() as connection:
            await connection.execute(text("SET TRANSACTION READ ONLY"))
            ping = await connection.scalar(text("SELECT 1"))
            postgis = await connection.scalar(text("SELECT PostGIS_Version()"))
            version = await connection.scalar(
                text("SELECT extversion FROM pg_extension WHERE extname = 'postgis'")
            )
            point = await connection.scalar(
                text("SELECT ST_AsText(ST_SetSRID(ST_MakePoint(77.2090, 28.6139), 4326))")
            )
    except Exception as exc:
        pytest.fail(f"Read-only DB checks failed ({type(exc).__name__}).", pytrace=False)
    finally:
        await engine.dispose()
    assert ping == 1 and postgis and version
    assert point == "POINT(77.209 28.6139)"
    print(f"PostGIS {version}; spatial query passed over certificate-verified client TLS")
