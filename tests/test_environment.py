import asyncio
from datetime import UTC, date, datetime

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from app.providers.environment_http import EnvironmentalHTTP, ProviderError, retry_delay
from app.providers.open_meteo import OpenMeteo
from app.providers.openaq import OpenAQ
from app.schemas.environment import Point, parse_time
from app.services import environment
from app.services.environment import Environment, EnvironmentCache

POINT = Point(latitude=28.63, longitude=77.21)
BASE = "/api/v1/environment"


def meteo_payload(mode="hourly"):
    times = "2025-06-01T12:00" if mode == "current" else ["2025-06-01T12:00", "2025-06-01T13:00"]

    def array(a, b):
        return a if mode == "current" else [a, b]

    return {
        "utc_offset_seconds": 0,
        "latitude": 28.75,
        "longitude": 77.25,
        mode: {
            "time": times,
            "interval": 900,
            "temperature_2m": array(32, None),
            "wind_speed_10m": array(18, 0),
            "surface_pressure": array(1000, 1002),
            "pm2_5": array(21, float("inf")),
            "european_aqi": array(65, None),
            "us_aqi": array(72, None),
        },
        mode + "_units": {
            "temperature_2m": "\u00b0C",
            "wind_speed_10m": "km/h",
            "surface_pressure": "invalid",
            "pm2_5": "\u03bcg/m\u00b3",
            "european_aqi": "EAQI",
            "us_aqi": "USAQI",
        },
    }


def response(payload):
    # Upstreams may emit non-standard NaN/Infinity. Keep that malformed data in the test.
    import json

    return httpx.Response(
        200, content=json.dumps(payload), headers={"Content-Type": "application/json"}
    )


@pytest.mark.parametrize(
    "product,classification,resolution",
    [
        ("weather", "FORECAST", None),
        ("air_quality", "FORECAST", 45000),
        ("archive", "REANALYSIS", 25000),
        ("historical_forecast", "FORECAST", None),
        ("single_run", "FORECAST", 9000),
    ],
)
async def test_meteo_normalization(settings, product, classification, resolution):
    def mocked(request):
        assert request.url.params["timezone"] == "GMT"
        if product == "archive":
            assert request.url.params["models"] == "era5"
        if product == "air_quality":
            assert request.url.params["domains"] == "cams_global"
        return response(meteo_payload())

    async with httpx.AsyncClient(transport=httpx.MockTransport(mocked)) as client:
        meteo = OpenMeteo(EnvironmentalHTTP(client, settings))
        day = date(2025, 6, 1)
        (result,) = await meteo.series(
            product,
            [POINT],
            start=day,
            end=day,
            run=parse_time("2025-06-01T00:00:00Z") if product == "single_run" else None,
        )
    assert result.requested == POINT and result.source_point != POINT
    assert result.source.classification == classification
    assert result.source.spatial_resolution_m == resolution
    assert result.valid_times[0].tzinfo is UTC
    if product == "air_quality":
        pm = result.parameters["pm2_5"]
        assert pm.values == [21, None] and pm.unit == "\u00b5g/m\u00b3"
        assert "invalid_value" in pm.quality_flags
        assert result.parameters["european_aqi"].aqi_standard == "EU"
        assert result.parameters["us_aqi"].aqi_standard == "US"
    else:
        assert result.parameters["temperature_2m"].values == [32, None]
        assert result.parameters["wind_speed_10m"].values == [5, 0]
        assert result.parameters["surface_pressure"].values == [None, None]
        assert "unexpected_unit" in result.parameters["surface_pressure"].quality_flags
        assert (
            "unsupported_or_omitted"
            in result.parameters["visibility" if product != "archive" else "is_day"].quality_flags
        )
    if product == "single_run":
        assert result.lead_seconds == [43200, 46800]
    else:
        assert result.source.initialized_at is None and result.lead_seconds is None


async def test_snapshot_weather_request_can_select_only_required_variables(settings):
    requested = None

    def mocked(request):
        nonlocal requested
        requested = request.url.params["current"].split(",")
        payload = meteo_payload("current")
        payload["current"] = {
        "time": payload["current"]["time"],
        "interval": 900,
        "temperature_2m": 32,
        "relative_humidity_2m": 45,
        "shortwave_radiation": 400,
        }

        payload["current_units"] = {
        "time": "iso8601",
        "interval": "seconds",
        "temperature_2m": "°C",
        "relative_humidity_2m": "%",
        "shortwave_radiation": "W/m²",
        }   
        return response(payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(mocked)) as client:
        provider = OpenMeteo(EnvironmentalHTTP(client, settings))
        await provider.series(
            "weather",
            [POINT],
            current=True,
            variables=("temperature_2m", "relative_humidity_2m", "shortwave_radiation"),
        )
    assert requested == ["temperature_2m", "relative_humidity_2m", "shortwave_radiation"]


@pytest.mark.parametrize("broken", ["array", "timeline", "multisite", "envelope"])
async def test_rejects_malformed_payload(settings, broken):
    payload = meteo_payload()
    if broken == "array":
        payload["hourly"]["wind_speed_10m"] = [2]
    elif broken == "timeline":
        payload["hourly"]["time"][1] = "2025-06-01T12:00"
    elif broken == "multisite":
        payload = [payload, payload]
    else:
        payload = {"wrong": "shape"}
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: response(payload))
    ) as client:
        provider = OpenMeteo(EnvironmentalHTTP(client, settings))
        with pytest.raises(ProviderError, match="INVALID_PROVIDER_RESPONSE"):
            await provider.series("weather", [POINT])
        with pytest.raises(ValueError, match="Unsupported"):
            await provider.series("weather", [POINT], variables=("unknown",))


def location():
    return {
        "id": 7,
        "name": "Example station",
        "isMobile": False,
        "provider": {"name": "Example operator"},
        "coordinates": {"latitude": 28, "longitude": 77},
        "sensors": [{"id": 9, "parameter": {"name": "no2", "units": "ppm"}}],
        "licenses": [{"name": "Example license", "attribution": {"name": "Example operator"}}],
    }


async def test_openaq_station_latest_and_history(settings):
    configured = settings.model_copy(
        update={"OPENAQ_ENABLED": True, "OPENAQ_API_KEY": SecretStr("mock-key")}
    )
    calls = []
    timestamp = {"utc": "2025-06-01T01:00:00Z"}
    parameter = {"name": "no2", "units": "ppm"}

    def mock(request):
        assert request.headers["X-API-Key"] == "mock-key"
        assert not request.url.params.get("api_key")
        path = request.url.path
        calls.append(path)
        if path.endswith("/latest"):
            rows = [{"locationsId": 7, "sensorsId": 9, "value": 0.12, "datetime": timestamp}]
        elif path.endswith(("/hours", "/measurements")):
            assert request.url.params["datetime_from"].endswith("+00:00")
            rows = [
                {
                    "parameter": parameter,
                    "value": None,
                    "period": {
                        "datetimeFrom": {"utc": "2025-06-01T00:00:00Z"},
                        "datetimeTo": timestamp,
                    },
                }
            ]
        else:
            rows = [location()]
            if path == "/v3/locations":
                assert request.url.params["radius"] == "25000"
        return response({"meta": {"found": 1}, "results": rows})

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as client:
        aq = OpenAQ(EnvironmentalHTTP(client, configured))
        discovery = await aq.stations(POINT, 25000, 1, 20)
        assert discovery.found == 1
        site = await aq.station(7)
        assert site.provider == "Example operator" and len(site.licenses) == 1
        latest = await aq.latest(site, 1, 20)
        assert latest.source.classification == "OBSERVED"
        assert latest.results[0].observed_at.tzinfo is UTC
        assert latest.results[0].value == 0.12 and latest.results[0].unit == "ppm"
        for hourly in (True, False):
            history = await aq.history(
                site,
                9,
                datetime(2025, 6, 1, tzinfo=UTC),
                datetime(2025, 6, 2, tzinfo=UTC),
                1,
                20,
                hourly=hourly,
            )
            (result,) = history.results
            assert result.interval_seconds == 3600 and result.value is None
            assert (result.observed_at is None) == hourly
        assert calls == [
            "/v3/locations",
            "/v3/locations/7",
            "/v3/locations/7/latest",
            "/v3/sensors/9/hours",
            "/v3/sensors/9/measurements",
        ]


@pytest.mark.parametrize("failure", ["500", "timeout", "429", "403", "redirect"])
async def test_transport_retry_rules(settings, failure):
    calls = 0

    def mock(request):
        nonlocal calls
        calls += 1
        if failure == "timeout":
            raise httpx.ReadTimeout("private URL", request=request)
        if failure == "429":
            return httpx.Response(429, headers={"Retry-After": "300"})
        if failure == "redirect":
            return httpx.Response(302, headers={"Location": "https://example.invalid/"})
        return httpx.Response(int(failure))

    cfg = settings.model_copy(
        update={"ENVIRONMENT_MAX_RETRIES": 1, "ENVIRONMENT_REQUEST_TIMEOUT_SECONDS": 2}
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as client:
        transport = EnvironmentalHTTP(client, cfg)
        with pytest.raises(ProviderError) as error:
            await transport.meteo("weather", {}, weight=1)
        assert "private URL" not in str(error.value)
        if failure == "429":
            with pytest.raises(ProviderError, match="PROVIDER_THROTTLED"):
                await transport.meteo("weather", {}, weight=1)
    assert calls == (2 if failure in {"500", "timeout"} else 1)
    assert retry_delay("3") == 3 and retry_delay("invalid") is None


async def test_respects_short_retry_after(settings):
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": "1"}) if calls == 1 else response({})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert await EnvironmentalHTTP(client, settings).meteo("weather", {}, weight=1) == {}
    assert calls == 2


async def test_provider_semaphore_and_deadline(settings):
    active = peak = 0

    async def slow(request):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        try:
            await asyncio.sleep(0.03)
            return response({})
        finally:
            active -= 1

    cfg = settings.model_copy(update={"ENVIRONMENT_MAX_CONCURRENT_REQUESTS": 2})
    async with httpx.AsyncClient(transport=httpx.MockTransport(slow)) as client:
        transport = EnvironmentalHTTP(client, cfg)
        await asyncio.gather(*(transport.meteo("weather", {}, weight=1) for _ in range(6)))
        assert peak == 2
        cfg = cfg.model_copy(update={"ENVIRONMENT_REQUEST_TIMEOUT_SECONDS": 0.01})
        with pytest.raises(ProviderError, match="PROVIDER_TIMEOUT"):
            await EnvironmentalHTTP(client, cfg).meteo("weather", {}, weight=1)


async def test_slow_success_uses_bounded_20_second_attempt(settings):
    async def slow(request):
        await asyncio.sleep(0.03)
        return response({"weather": "ok"})

    cfg = settings.model_copy(update={"ENVIRONMENT_REQUEST_TIMEOUT_SECONDS": 0.1})
    async with httpx.AsyncClient(transport=httpx.MockTransport(slow)) as client:
        assert await EnvironmentalHTTP(client, cfg).meteo("weather", {}, weight=1) == {
            "weather": "ok"
        }


async def test_exhausted_timeout_budget_does_not_start_unbounded_retries(settings):
    calls = 0

    async def slow(request):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.2)
        return response({})

    cfg = settings.model_copy(
        update={"ENVIRONMENT_REQUEST_TIMEOUT_SECONDS": 0.1, "ENVIRONMENT_MAX_RETRIES": 3}
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(slow)) as client:
        with pytest.raises(ProviderError, match="PROVIDER_TIMEOUT"):
            await EnvironmentalHTTP(client, cfg).meteo("weather", {}, weight=1)
    assert calls <= 2


async def test_cache_deduplication_expiration_and_stale(monkeypatch):
    now, calls = 0, 0
    monkeypatch.setattr(environment, "monotonic", lambda: now)
    cache = EnvironmentCache(capacity=1, stale_limit=10)

    async def load():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0)
        return "sample"

    async def fail():
        raise ProviderError("DOWN", transient=True)

    a, b = await asyncio.gather(cache.get("x", 5, load), cache.get("x", 5, load))
    assert a.data == b.data and calls == 1
    now = 4
    assert (await cache.get("x", 5, load)).cache == "hit"
    now = 6
    stale = await cache.get("x", 5, fail)
    assert stale.freshness == "stale" and stale.cache_age_seconds == 6
    now = 15
    with pytest.raises(ProviderError, match="DOWN"):
        await cache.get("x", 5, fail)
    await cache.get("x", 5, load)
    await cache.get("y", 5, load)
    assert set(cache.entries) == {"y"}


@pytest.mark.parametrize("lat,lon", [(91, 0), (0, 181), ("nan", 0), (0, "inf")])
def test_rejects_invalid_coordinates(lat, lon):
    with pytest.raises(ValidationError):
        Point(latitude=lat, longitude=lon)


async def test_guest_routes_partial_failure_status_and_openapi(app, client_for):
    calls = []

    def mock(request):
        calls.append(request.url.host)
        if "air-quality" in request.url.host:
            return httpx.Response(503)
        mode = "current" if "current" in request.url.params else "hourly"
        return response(meteo_payload(mode))

    async with (
        client_for(app) as client,
        httpx.AsyncClient(transport=httpx.MockTransport(mock)) as upstream,
    ):
        app.state.environment = Environment(
            upstream, app.state.settings.model_copy(update={"ENVIRONMENT_MAX_RETRIES": 0})
        )
        statuses = await client.get(BASE + "/providers/status")
        assert statuses.json() == {"open_meteo": "configured", "openaq": "not_configured"}
        assert not calls
        params = POINT.model_dump()
        one = await client.get(BASE + "/current", params=params)
        assert one.status_code == 200
        assert one.json()["status"] == "degraded"
        assert one.json()["weather"]["data"]["data"]["source"]["classification"] == "MODEL_ESTIMATE"
        assert one.json()["air_quality"]["status"] == "unavailable"
        assert (await client.get(BASE + "/current", params=params)).json()["weather"]["data"][
            "cache"
        ] == "hit"
        assert calls.count("api.open-meteo.com") == 1
        assert (
            await client.get(BASE + "/current", params={"latitude": 150, "longitude": 1})
        ).status_code == 422
        assert (
            await client.get(BASE + "/forecast", params=params | {"hours": 73})
        ).status_code == 422
        assert (
            await client.get(BASE + "/stations", params=params | {"radius_m": 25001})
        ).status_code == 422
        assert (await client.get(BASE + "/stations", params=params)).json()["error"][
            "code"
        ] == "PROVIDER_NOT_CONFIGURED"
        schema = (await client.get("/openapi.json")).json()
        assert BASE + "/stations/{station_id}/latest" in schema["paths"]
        assert not any("historical" in route for route in schema["paths"])


async def test_complete_failure_and_public_rate_limit(app, client_for):
    async with (
        client_for(app) as client,
        httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(403, text="private-secret")
            )
        ) as upstream,
    ):
        app.state.environment = Environment(upstream, app.state.settings)
        unavailable = await client.get(BASE + "/forecast", params=POINT.model_dump())
        assert unavailable.status_code == 503 and "private-secret" not in unavailable.text
        for _ in range(29):
            assert (await client.get(BASE + "/providers/status")).status_code == 200
        limited = await client.get(
            BASE + "/providers/status", headers={"X-Forwarded-For": "198.51.100.1"}
        )
        assert limited.status_code == 429 and limited.headers["Retry-After"]
