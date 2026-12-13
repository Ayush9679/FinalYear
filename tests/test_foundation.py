import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError
from starlette.exceptions import HTTPException

from app.core.config import Settings
from app.core.database import get_db
from app.core.exceptions import AppError
from app.main import create_app


def test_required_url(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        Settings(_env_file=None)


@pytest.mark.parametrize("env", ["development", "test", "staging", "prod"])
def test_environment(settings, env):
    production = (
        {
            "REDIS_URL": "rediss://redis.example.test:6380/0",
            "TRUSTED_HOSTS": ["api.example.test"],
            "EMAIL_BACKEND": "smtp",
            "EMAIL_HOST": "smtp.example.test",
            "EMAIL_USE_TLS": True,
            "ACCOUNT_LINK_BASE_URL": "https://app.example.test/account",
        }
        if env == "prod"
        else {}
    )
    updated = Settings(
        _env_file=None, DATABASE_URL=settings.DATABASE_URL, ENVIRONMENT=env, **production
    )
    assert updated.docs_enabled == (env in {"development", "test"})


def test_production_requires_tls_redis_and_trusted_hosts(settings):
    with pytest.raises(ValidationError, match="REDIS_URL"):
        Settings(_env_file=None, DATABASE_URL=settings.DATABASE_URL, ENVIRONMENT="production")
    with pytest.raises(ValidationError, match="TLS"):
        Settings(
            _env_file=None,
            DATABASE_URL=settings.DATABASE_URL,
            ENVIRONMENT="production",
            REDIS_URL="redis://localhost:6379/0",
            TRUSTED_HOSTS=["api.example.test"],
        )
    with pytest.raises(ValidationError, match="TRUSTED_HOSTS"):
        Settings(
            _env_file=None,
            DATABASE_URL=settings.DATABASE_URL,
            ENVIRONMENT="production",
            REDIS_URL="rediss://redis.example.test:6380/0",
        )


def test_invalid_settings_and_secrets(settings):
    assert "example-password" not in repr(settings)
    with pytest.raises(ValidationError, match="ENVIRONMENT"):
        Settings(_env_file=None, DATABASE_URL=settings.DATABASE_URL, ENVIRONMENT="unknown")
    with pytest.raises(ValidationError) as exc:
        Settings(
            _env_file=None, DATABASE_URL="postgresql://user:secret-marker@host/db?sslmode=disable"
        )
    assert "secret-marker" not in str(exc.value)


@pytest.mark.parametrize("path", ["/", "/health", "/api/v1/health", "/docs", "/openapi.json"])
async def test_app_endpoints(app, path, client_for):
    async with client_for(app) as client:
        response = await client.get(path)
        assert response.status_code == 200
        if path.endswith("health"):
            assert response.json() == {
                "status": "healthy",
                "service": "econav-api",
                "version": "0.1.0",
            }
        elif path == "/openapi.json":
            assert {"/", "/health", "/ready", "/api/v1/health"} <= response.json()["paths"].keys()


async def test_docs_disabled(settings, client_for):
    async with client_for(
        create_app(settings.model_copy(update={"ENVIRONMENT": "production"}))
    ) as client:
        assert (await client.get("/openapi.json")).status_code == 404


@pytest.mark.parametrize("scenario", ["ok", "offline", "missing_postgis", "timeout"])
async def test_readiness(app, scenario, client_for):
    session = AsyncMock()
    # AsyncSession.begin() returns an async context manager directly.
    session.begin = lambda: AsyncMock()
    if scenario == "timeout":

        async def delayed(*_):
            await asyncio.sleep(1)

        session.execute.side_effect = delayed
    elif scenario == "offline":
        session.execute.side_effect = OperationalError(None, None, OSError("private-host"))
    else:
        session.scalar.side_effect = [1, "3.6" if scenario == "ok" else None]
    app.dependency_overrides[get_db] = lambda: session
    async with client_for(app) as client:
        response = await client.get("/ready")
        assert response.status_code == (200 if scenario == "ok" else 503)
        if scenario != "ok":
            assert response.json()["error"]["code"] == "DATABASE_UNAVAILABLE"
            assert "private-host" not in response.text
        assert (await client.get("/health")).status_code == 200


async def test_errors_and_request_ids(app, client_for):
    @app.get("/validation")
    def validation(value: int):
        return value

    @app.get("/custom")
    def custom():
        raise AppError(409, "CONFLICT", "Conflict.")

    @app.get("/http")
    def http_error():
        raise HTTPException(401, "private detail", headers={"WWW-Authenticate": "Bearer"})

    @app.get("/unexpected")
    def unexpected():
        raise ValueError("private detail")

    seen = set()
    async with client_for(app) as client:
        for path, status, code in [
            ("/absent", 404, "NOT_FOUND"),
            ("/validation?value=private-detail", 422, "VALIDATION_ERROR"),
            ("/custom", 409, "CONFLICT"),
            ("/http", 401, "UNAUTHORIZED"),
            ("/unexpected", 500, "INTERNAL_ERROR"),
        ]:
            response = await client.get(path, headers={"X-Request-ID": "untrusted"})
            assert response.status_code == status
            assert response.json()["error"]["code"] == code
            request_id = response.headers["X-Request-ID"]
            assert response.json()["error"]["request_id"] == request_id
            assert request_id != "untrusted" and request_id not in seen
            assert "private" not in response.text
            assert response.headers["X-Content-Type-Options"] == "nosniff"
            if path == "/http":
                assert response.headers["WWW-Authenticate"] == "Bearer"
            seen.add(request_id)


async def test_cors(app, client_for):
    async with client_for(app) as client:
        allowed = await client.get("/health", headers={"Origin": "https://dashboard.example"})
        blocked = await client.get("/health", headers={"Origin": "https://other.example"})
        assert allowed.headers["Access-Control-Allow-Origin"] == "https://dashboard.example"
        assert "X-Request-ID" in allowed.headers["Access-Control-Expose-Headers"].split(", ")
        assert "Access-Control-Allow-Origin" not in blocked.headers


async def test_http_client_lifecycle(app, client_for):
    async with client_for(app):
        client = app.state.http_client
        assert not client.is_closed
    assert client.is_closed


@pytest.mark.parametrize("fails", [False, True])
async def test_database_dependency_closes_and_rolls_back(fails):
    session = AsyncMock()
    context = AsyncMock()
    context.__aenter__.return_value = session
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(sessions=lambda: context)))
    dependency = get_db(request)
    assert await anext(dependency) is session
    if fails:
        with pytest.raises(ValueError, match="controlled failure"):
            await dependency.athrow(ValueError("controlled failure"))
        session.rollback.assert_awaited_once()
    else:
        with pytest.raises(StopAsyncIteration):
            await anext(dependency)
        session.rollback.assert_not_awaited()
    context.__aexit__.assert_awaited_once()


@pytest.mark.parametrize("env", ["development", "testing", "staging", "production"])
def test_runtime_database_selection(settings, env):
    configured = settings.model_copy(update={"ENVIRONMENT": env})
    expected = "example.invalid" if env == "production" else "dev.example.invalid"
    assert configured.runtime_database_url().host == expected


@pytest.mark.parametrize("env", ["staging", "production"])
def test_alembic_rejects_deployed_environments(settings, env):
    configured = settings.model_copy(update={"ENVIRONMENT": env})
    with pytest.raises(RuntimeError, match="development or testing"):
        configured.migration_database_url()


@pytest.mark.parametrize(
    "host",
    [None, "production.example.invalid", "DIRECT.example.invalid.", "dev-pooler.example.invalid"],
)
def test_nonproduction_rejects_missing_pooled_and_protected_targets(host):
    local = Settings(
        _env_file=None,
        ENVIRONMENT="development",
        DATABASE_URL="postgresql://unit:placeholder@Production-pooler.example.invalid/econav",
        DATABASE_URL_DIRECT="postgresql://unit:placeholder@direct.example.invalid/econav",
        MIGRATION_DATABASE_URL=f"postgresql://unit:placeholder@{host}/other" if host else None,
    )
    with pytest.raises(RuntimeError, match="separate direct non-production endpoint"):
        create_app(local)
    with pytest.raises(RuntimeError, match="separate direct non-production endpoint"):
        local.migration_database_url()
