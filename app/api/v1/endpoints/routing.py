from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.api.dependencies.auth import Database, Principal, optional_user
from app.core.exceptions import AppError, error_docs
from app.models.auth import UserPreferences
from app.schemas.routing import DepartureWindow, Exposure, Journey, PuraJourney, RoutingResult
from app.services.routing.engine import ALGORITHM, MODES
from app.services.routing.service import DEFAULTS

OptionalUser = Annotated[Principal | None, Depends(optional_user)]


async def allow(request: Request):
    if not request.app.state.settings.ROUTING_ENABLED:
        raise AppError(503, "ROUTING_DISABLED", "Pedestrian routing is disabled.")
    await request.app.state.routing_limits.check(request, "routing", 12)


router = APIRouter(
    prefix="/routes",
    tags=["pedestrian routing"],
    dependencies=[Depends(allow)],
    responses=error_docs(401, 404, 422, 429, 503),
)


async def execute(request, db, principal, data):
    saved = await db.get(UserPreferences, principal.user.id) if principal else None
    return await request.app.state.routing.run(data, saved)


@router.get("/modes")
async def modes(request: Request):
    cfg = request.app.state.settings
    return {
        "algorithm": ALGORITHM,
        "modes": MODES,
        "default_preferences": DEFAULTS,
        "required_data": {
            "heat": ["EHES"],
            "pollution": ["PM2.5"],
            "balanced": ["EHES", "PM2.5"],
            "personalized": "Positive environmental weights require complete edge coverage.",
        },
        "limits": {
            "alternatives": 3,
            "snap_m": min(
                cfg.ROUTING_MAX_SNAP_DISTANCE_METERS, cfg.GEOSPATIAL_MAX_SNAP_DISTANCE_METERS
            ),
            "journey_m": cfg.ROUTING_MAX_JOURNEY_METERS,
            "segments": 500,
        },
        "normalization": {"heat_score": 100, "pm25_ug_m3": 100, "walking_time_minutes": 1},
        "limitations": [
            "Static environmental snapshots",
            "Bounded constrained search",
            "Uniform modeled pollution background",
        ],
    }


@router.post("/compare", response_model=RoutingResult)
async def compare(request: Request, db: Database, principal: OptionalUser, data: Journey):
    return await execute(request, db, principal, data)


@router.post("/optimize", response_model=RoutingResult)
async def optimize(request: Request, db: Database, principal: OptionalUser, data: Journey):
    return await execute(request, db, principal, data)


@router.post("/exposure", response_model=RoutingResult)
async def exposure(request: Request, db: Database, principal: OptionalUser, data: Exposure):
    return await execute(request, db, principal, data)


@router.get("/pura/status")
async def pura_status(request: Request):
    cfg = request.app.state.settings
    return {
        "algorithm": cfg.PURA_ALGORITHM_VERSION,
        "forecast_based_routing": cfg.PURA_ENABLED,
        "objectives": ["time", "experimental_heat", "modeled_pm25"],
        "inactive_objectives": {"uncertainty": "No approved calibrated model is registered."},
        "limits": {
            "time_step_seconds": cfg.PURA_TIME_STEP_SECONDS,
            "max_labels": cfg.PURA_MAX_TOTAL_LABELS,
            "max_departure_candidates": cfg.PURA_MAX_DEPARTURE_CANDIDATES,
        },
        "limitations": [
            "Approximate time-discretized search",
            "Regional modeled pollution",
            "EHES is experimental",
            "No operational ML prediction is approved",
        ],
    }


async def execute_pura(request, db, principal, data):
    saved = await db.get(UserPreferences, principal.user.id) if principal else None
    return await request.app.state.routing.pura(data, saved)


@router.post("/pura/optimize")
async def pura_optimize(request: Request, db: Database, principal: OptionalUser, data: PuraJourney):
    return await execute_pura(request, db, principal, data)


@router.post("/pura/compare")
async def pura_compare(request: Request, db: Database, principal: OptionalUser, data: PuraJourney):
    return await execute_pura(request, db, principal, data)


@router.post("/pura/departure-times")
async def pura_departures(
    request: Request, db: Database, principal: OptionalUser, data: DepartureWindow
):
    saved = await db.get(UserPreferences, principal.user.id) if principal else None
    return await request.app.state.routing.pura_departures(data, saved)
