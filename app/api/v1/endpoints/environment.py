from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request

from app.core.exceptions import error_docs
from app.providers.environment_http import ProviderError
from app.schemas.environment import (
    Cached,
    Combined,
    Point,
    ProviderStatus,
    Series,
    Station,
    StationPage,
    StationReadings,
)
from app.services.environment import Environment, public_provider_error


async def limit_environment(request: Request) -> None:
    await request.app.state.environment_limits.check(request, "environment", 30)


router = APIRouter(
    prefix="/environment",
    tags=["environment"],
    dependencies=[Depends(limit_environment)],
    responses=error_docs(422, 429, 503),
)
Coordinates = Annotated[Point, Query()]
Hours = Annotated[int, Query(ge=1, le=72, description="Number of hourly timestamps")]
StationID = Annotated[int, Path(gt=0, le=2**31 - 1)]
PageNumber = Annotated[int, Query(ge=1, le=20)]
PageSize = Annotated[int, Query(ge=1, le=50)]


def service(request: Request) -> Environment:
    return request.app.state.environment


Environmental = Annotated[Environment, Depends(service)]


@router.get("/current")
async def current(env: Environmental, point: Coordinates) -> Combined:
    return await env.combined(point, current=True, hours=1)


@router.get("/forecast")
async def forecast(env: Environmental, point: Coordinates, hours: Hours = 24) -> Combined:
    return await env.combined(point, current=False, hours=hours)


@router.get("/weather/forecast")
async def weather(env: Environmental, point: Coordinates, hours: Hours = 24) -> Cached[Series]:
    try:
        return await env.series("weather", point, current=False, hours=hours)
    except ProviderError as exc:
        raise public_provider_error(exc) from None


@router.get("/air-quality/forecast")
async def air_quality(env: Environmental, point: Coordinates, hours: Hours = 24) -> Cached[Series]:
    try:
        return await env.series("air_quality", point, current=False, hours=hours)
    except ProviderError as exc:
        raise public_provider_error(exc) from None


@router.get("/providers/status", response_model=ProviderStatus)
async def providers(env: Environmental) -> ProviderStatus:
    return env.status()


@router.get("/stations")
async def stations(
    env: Environmental,
    latitude: Annotated[float, Query(ge=-90, le=90, allow_inf_nan=False)],
    longitude: Annotated[float, Query(ge=-180, le=180, allow_inf_nan=False)],
    radius_m: Annotated[int, Query(ge=1, le=25000)] = 10000,
    page: PageNumber = 1,
    limit: PageSize = 20,
) -> Cached[StationPage]:
    try:
        return await env.stations(
            Point(latitude=latitude, longitude=longitude), radius_m, page, limit
        )
    except ProviderError as exc:
        raise public_provider_error(exc) from None


@router.get("/stations/{station_id}", responses=error_docs(404))
async def station(env: Environmental, station_id: StationID) -> Cached[Station]:
    try:
        return await env.station(station_id)
    except ProviderError as exc:
        raise public_provider_error(exc) from None


@router.get("/stations/{station_id}/latest", responses=error_docs(404))
async def latest(
    env: Environmental, station_id: StationID, page: PageNumber = 1, limit: PageSize = 20
) -> Cached[StationReadings]:
    try:
        return await env.latest(station_id, page, limit)
    except ProviderError as exc:
        raise public_provider_error(exc) from None
