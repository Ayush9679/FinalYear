from contextlib import asynccontextmanager
from secrets import token_hex

import httpx
import pytest

from app.core.config import Settings
from app.main import create_app


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        DATABASE_URL="postgresql://unit:example-password@example.invalid/econav",
        MIGRATION_DATABASE_URL="postgresql://unit:example-password@dev.example.invalid/econav",
        ENVIRONMENT="testing",
        JWT_SECRET_KEY=token_hex(32),
        CORS_ORIGINS=["https://dashboard.example"],
        DB_READINESS_TIMEOUT=0.02,
    )


@pytest.fixture
def app(settings):
    return create_app(settings)


@pytest.fixture
def client_for():
    @asynccontextmanager
    async def client(app):
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as http,
        ):
            yield http

    return client
