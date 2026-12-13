from fastapi import APIRouter

from app.api.v1.endpoints import (
    auth,
    environment,
    geospatial,
    navigation,
    predictions,
    risk,
    routing,
    users,
)
from app.api.v1.endpoints.health import health


def create_router(prefix: str) -> APIRouter:
    router = APIRouter(prefix=prefix)
    router.add_api_route("/health", health, methods=["GET"], tags=["health"])
    router.include_router(auth.router)
    router.include_router(users.router)
    router.include_router(environment.router)
    router.include_router(geospatial.router)
    router.include_router(risk.router)
    router.include_router(routing.router)
    router.include_router(navigation.router)
    router.include_router(predictions.router)
    return router
