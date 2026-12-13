from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from secrets import token_urlsafe

import httpx
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import async_sessionmaker
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.ai.inference import PredictionService
from app.api.v1.endpoints.health import health, ready
from app.api.v1.router import create_router
from app.core.config import Settings, get_settings
from app.core.database import make_engine
from app.core.exceptions import register_handlers
from app.core.logging import configure_logging
from app.core.middleware import (
    MaxRequestBody,
    RequestContext,
    RequestMetrics,
    UnexpectedErrors,
    metrics_response,
)
from app.core.rate_limit import AuthRateLimiter
from app.core.security import Passwords
from app.services.email_delivery import EmailDelivery
from app.services.environment import Environment
from app.services.navigation import Navigation
from app.services.routing.service import Routing


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else get_settings()
    database_url = settings.runtime_database_url()
    settings.jwt_key()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(
            "DEBUG"
            if settings.ECONAV_DEBUG and settings.ENVIRONMENT == "development"
            else settings.LOG_LEVEL
        )
        redis = None
        if settings.REDIS_URL is not None:
            redis = Redis.from_url(
                settings.REDIS_URL.get_secret_value(),
                socket_connect_timeout=settings.REDIS_CONNECT_TIMEOUT,
                socket_timeout=settings.REDIS_CONNECT_TIMEOUT,
                health_check_interval=30,
                decode_responses=False,
            )
            await redis.ping()
        app.state.redis = redis
        prefix = settings.REDIS_RATE_LIMIT_PREFIX
        app.state.auth_limits = AuthRateLimiter(
            redis, prefix, message="Too many authentication requests."
        )
        app.state.geo_limits = AuthRateLimiter(
            redis, prefix, message="Too many geospatial requests."
        )
        app.state.environment_limits = AuthRateLimiter(
            redis, prefix, message="Too many environmental requests."
        )
        app.state.passwords = Passwords()
        app.state.passwords.dummy_hash = await app.state.passwords.hash(token_urlsafe(32))
        app.state.email_delivery = EmailDelivery(settings)
        engine = make_engine(settings, database_url)
        app.state.sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        app.state.routing_limits = AuthRateLimiter(
            redis, prefix, message="Too many route requests."
        )
        try:
            async with httpx.AsyncClient(timeout=settings.HTTP_TIMEOUT) as client:
                app.state.http_client = client
                app.state.environment = Environment(client, settings, redis=redis)
                app.state.routing = Routing(settings, app.state.sessions, app.state.environment)
                app.state.navigation = Navigation(app.state.routing, settings, redis=redis)
                app.state.predictions = PredictionService(settings, app.state.environment)
                try:
                    yield
                finally:
                    await app.state.predictions.registry.close()
                    await app.state.environment.cache.close()
        finally:
            if hasattr(app.state, "routing"):
                await app.state.routing.close()
            if hasattr(app.state, "navigation"):
                await app.state.navigation.close()
            await engine.dispose()
            if redis is not None:
                await redis.aclose()

    app = FastAPI(
        title=settings.PROJECT_NAME,
        version=settings.VERSION,
        lifespan=lifespan,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url="/redoc" if settings.docs_enabled else None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
    )
    app.state.settings = settings
    app.state.request_metrics = RequestMetrics()

    if settings.METRICS_ENABLED:
        app.add_api_route(
            "/metrics",
            lambda: metrics_response(app.state.request_metrics),
            methods=["GET"],
            include_in_schema=False,
            tags=["observability"],
        )

    @app.get("/", tags=["health"])
    async def root() -> dict[str, str]:
        return {
            "name": settings.PROJECT_NAME,
            "version": settings.VERSION,
            "api_prefix": settings.API_V1_PREFIX,
        }

    app.add_api_route("/health", health, methods=["GET"], tags=["health"])
    app.add_api_route(
        "/ready",
        ready,
        methods=["GET"],
        tags=["health"],
        responses={503: {"description": "Database unavailable"}},
    )
    app.include_router(create_router(settings.API_V1_PREFIX))
    register_handlers(app)
    if settings.TRUSTED_HOSTS:
        app.add_middleware(
            TrustedHostMiddleware, allowed_hosts=settings.TRUSTED_HOSTS, www_redirect=False
        )
    app.add_middleware(UnexpectedErrors)
    app.add_middleware(MaxRequestBody, max_bytes=settings.MAX_REQUEST_BODY_BYTES)
    if settings.CORS_ORIGINS:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.CORS_ORIGINS,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Content-Type", "Authorization"],
            expose_headers=["X-Request-ID", "Retry-After", "WWW-Authenticate"],
        )
    documentation_paths = ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect")
    app.add_middleware(
        RequestContext,
        public_paths=documentation_paths if settings.docs_enabled else (),
        metrics=app.state.request_metrics if settings.METRICS_ENABLED else None,
    )
    return app
