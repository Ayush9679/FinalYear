# Environmental data

Phase 3 integrates public gridded products and optional station data. Provider adapters own request construction and normalization. The service reuses the FastAPI lifespan HTTPX client and combines weather and modeled pollution concurrently. Research persistence runs through a separate CLI using the existing protected development database selector.

## Mobile API

All routes are GET under `/api/v1/environment`. Guests and signed-in mobile clients can use the same contract. Latitudes and longitudes are finite WGS 84 decimal degrees. GeoJSON clients use longitude first.

| Route | Query parameters | JSON response |
| --- | --- | --- |
| `/current` | `latitude`, `longitude` | Separate current weather and modeled air-quality components |
| `/forecast` | Coordinates, `hours` from 1 to 72, default 24 | Separate hourly forecast components |
| `/weather/forecast` | Coordinates, `hours` | One cached weather series |
| `/air-quality/forecast` | Coordinates, `hours` | One cached modeled pollution series |
| `/stations` | Coordinates, `radius_m` from 1 to 25,000, `page` from 1 to 20, `limit` from 1 to 50 | OpenAQ station metadata, sensors, operator, and available licenses |
| `/stations/{station_id}` | Positive station ID | One OpenAQ station, including first and last timestamps when reported |
| `/stations/{station_id}/latest` | Station ID, `page`, `limit` | Station metadata and sensor observations with timestamps |
| `/providers/status` | None | Provider configuration status from local settings |

For example, `GET /api/v1/environment/forecast?latitude=28.6328&longitude=77.2197&hours=6` returns six hourly timestamps per available component. A combined response carries `status` and independent `weather` and `air_quality` components. A component can be `available`, `stale`, `unavailable`, or `disabled`. Responses with one usable component are HTTP 200 and `degraded`. A complete outage returns HTTP 503. Invalid inputs return 422, absent stations 404, and local throttling 429 with `Retry-After`. The OpenAQ status field reports configuration only and makes no upstream request.

A gridded series contains `source`, `requested`, `source_point`, `valid_times`, `temporal_resolution_seconds`, and `parameters`. Match each variable's `values[i]` to `valid_times[i]`. Each column carries its canonical unit, upstream unit, applicable AQI standard, and quality flags. A null value means missing or unusable input. Unknown resolutions, initializations, and lead times are null. OpenAQ readings expose sensor IDs, units, and observation times or interval boundaries. The cache wrapper reports `cache`, `freshness`, and `cache_age_seconds`. For current conditions and latest station readings it also reports `data_age_seconds`, computed from the newest returned valid time.

## Providers and scientific meaning

| Provider product | Classification and limits |
| --- | --- |
| Open-Meteo Weather Forecast | Current conditions are model estimates. Hourly forecasts use the provider's automatic model selection. Per-variable model identity, resolution, and run initialization may be unknown. The service supports the listed current and hourly variables. Open-Meteo daily variables use separate aggregate names and are outside this hourly contract. |
| Open-Meteo Air Quality | CAMS Global modeled current and forecast values. Approximate native grid spacing is 45 km and the native temporal interval is three hours. The provider publishes hourly output. EU and US AQI are identified separately. |
| Open-Meteo Historical Weather | ERA5 hourly reanalysis at approximately 25 km native grid spacing. ERA5 incorporates observations as part of reanalysis. |
| Open-Meteo Historical Forecast | Historical hourly forecasts stitched from archived runs. Forecast initialization and lead time are unknown in this endpoint's response. |
| Open-Meteo Single Runs | Research-only ECMWF IFS HRES archived runs. The selected explicit UTC initialization and lead time are retained. Use actual archived runs for lead-time evaluation. |
| OpenAQ v3 | Monitoring-station observations. Latest values, raw sensor readings, and provider-aggregated hours retain original units and available station, sensor, and operator metadata. The hourly aggregate has interval boundaries and no instantaneous observation time. |

Provider documentation includes the supported daily aggregates, update schedules, coverage, and attribution. [Weather Forecast](https://open-meteo.com/en/docs), [Air Quality](https://open-meteo.com/en/docs/air-quality-api), [Historical Weather](https://open-meteo.com/en/docs/historical-weather-api), [Historical Forecast](https://open-meteo.com/en/docs/historical-forecast-api), [Single Runs](https://open-meteo.com/en/docs/single-runs-api), [OpenAQ v3](https://docs.openaq.org/)

Weather fields include 2 m temperature, relative humidity, apparent temperature, dew point, 10 m wind and gusts, direction, cloud cover, precipitation, surface pressure, WMO code, day/night, UV, shortwave, direct and diffuse radiation, and visibility where available. For ERA5 the selected field list excludes UV and visibility. Modeled pollution fields include PM2.5, PM10, CO, NO2, SO2, ozone, dust, EU AQI, US AQI and UV. Some returned values can be null. UTC timestamps distinguish valid, retrieval, observation, and initialization times. The location returned by a provider can differ from the requested point.

Temperatures are in degrees Celsius, humidity and cloud cover in percent, wind in m/s, direction in degrees, precipitation in mm, surface pressure in hPa, visibility in metres, radiation in watts per square metre, and particulate and gas mass concentrations in micrograms per cubic metre when provided. Wind values explicitly supplied in km/h are divided by 3.6. Greek mu and micro-sign spellings are normalized without changing mass concentrations. Station gases reported in ppm or ppb retain those units. Unexpected or missing unit metadata can yield a null rather than an assumed conversion. EU and US AQI cannot be presented as Indian CPCB AQI.

Coarse provider grids are insufficient to establish street-level environmental accuracy. Station coverage and exposure representativeness vary by pollutant, time, site, and measurement method. Apparent temperature is the provider's reported metric. It has no UTCI or WBGT interpretation. Data-quality flags describe availability, validity, and provenance. They carry no calibrated uncertainty or confidence probability.

## Terms, quotas and resilience

Open-Meteo's free hosted service is for non-commercial use. Its published ceilings are 600 calls/min, 5,000/hr, 10,000/day, and 300,000/month. Billing units can depend on locations, variables, and range. The app's per-process rolling budgets stay below those limits and conservatively weight batch and variable counts. Preserve Open-Meteo and original source credit, including CAMS for the air-quality product, and indicate normalization changes. The open-source server licence, data licence, and terms of hosted access are separate. [Open-Meteo terms](https://open-meteo.com/en/terms), [pricing](https://open-meteo.com/en/pricing), [licence](https://open-meteo.com/en/licence)

OpenAQ's documented general-use quota is 60/min and 2,000/hr. Register an account and obtain a key from OpenAQ, then set `OPENAQ_ENABLED=true` and `OPENAQ_API_KEY` locally. Requests send `X-API-Key` only to the fixed OpenAQ v3 host. Preserve applicable third-party provider attribution and license periods. If no key is configured, OpenAQ reports `not_configured` and Open-Meteo remains available. [OpenAQ API key](https://docs.openaq.org/using-the-api/api-key), [rate limits](https://docs.openaq.org/using-the-api/rate-limits), [terms](https://docs.openaq.org/about/terms)

The shared transport sets connect/read timeouts and an overall deadline, limits concurrent requests and response size, and retries temporary transport or server failures with backoff and jitter. It honors `Retry-After` and quota reset metadata where returned. Provider hosts are fixed and redirects are disabled. Public peer throttling is 30 requests/min per process. Deployment with several processes or other clients sharing the same provider account needs coordinated quotas.

Open-Meteo weather and air-quality `Series` responses use a versioned, validated JSON cache in Redis shared across workers. Cache keys are SHA-256 digests of provider, product, exact coordinates, current/forecast mode, and horizon; values retain provider identity, source point, request/retrieval times, validity times, parameters, and quality flags. The fingerprint derived from an identical forecast bundle remains stable. A Redis sorted-set index bounds shared entries to 512 by default. Each item expires after its freshness window plus the configured one-hour stale grace. A bounded Redis lease deduplicates cross-worker misses, with a timeout longer than the configured provider request deadline.

When Redis is unavailable, the existing bounded per-worker LRU and in-process miss coalescing are used. This may cause up to one bounded provider request per worker; provider HTTP concurrency, deadlines, retries, and rolling budgets still apply. Transient provider errors can return only a previously cached value within the stale grace and mark it `stale`; no values are fabricated. Without an eligible cached value, the provider response remains unavailable. Station and latest-observation caches remain bounded per worker. Compose disables Redis persistence. Production Redis persistence/backup rules must enforce the same environmental TTLs and must exclude ephemeral navigation sessions and GPS state. Cache windows are policy values, independent of provider update cadence and observation age.

## Research collection

Run from the repository root. Apply `alembic upgrade head` to the guarded development target before using `--persist`.

```powershell
$python = '.\venv\Scripts\python.exe'
& $python -m scripts.ingest_environmental_data --product archive --start 2025-06-01 --end 2025-06-01 --variables temperature_2m,wind_speed_10m --request-limit 1 --dry-run
& $python -m scripts.ingest_environmental_data --product archive --start 2025-06-01 --end 2025-06-01 --variables temperature_2m,wind_speed_10m --request-limit 1 --persist
& $python -m scripts.ingest_environmental_data --product single_run --run 2025-06-01T00:00:00Z --variables temperature_2m --format json
```

Use repeated `--point LAT LON` arguments or a CSV with `latitude,longitude` headers. The default point is in Delhi. Requests batch up to five coordinates where supported and accept up to 25 study points. Date-based jobs accept up to 14 past UTC days. Use `--product historical_forecast` for the stitched series. Use `--product station_measurements` or `--product station_hourly` with dates, `--station-id`, `--sensor-id` and `--pages` for OpenAQ. Pagination and request limits are intentional. Increase coverage through separate bounded runs. The dry run makes no provider or database calls.

Outputs are normalized CSV or JSON and a versioned manifest with source model, acquisition, timing, spatial resolution, units, attribution, and missing-value counts. Use a distinct output folder per study partition to keep each manifest. Content-addressed filenames and idempotent inserts permit re-running a partition after interruption. The CLI is run by an operator with local workspace access, and historical ingestion has no public API route.

Revision `0002_environment` adds `environmental_datasets`. It stores compact normalized JSONB snapshots with typed, indexed provider/product, valid-time, and initialization metadata. The content fingerprint excludes retrieval time and preserves distinct known runs and changed source payloads. This supplies repeatable bounded research storage without duplicating a table row for each variable and timestep. Public guest coordinates are stored only in memory for caching and are never associated with a user ID in research persistence. The downgrade removes this table. Validate it only in a disposable environment or while the table is demonstrably empty.

## Tests

```powershell
& $python -m pytest -q
$env:ECONAV_LIVE_DB_TESTS = '1'
$env:ECONAV_LIVE_ENV_TESTS = '1'
& $python -m pytest -q
Remove-Item Env:ECONAV_LIVE_DB_TESTS
Remove-Item Env:ECONAV_LIVE_ENV_TESTS
```

The default suite uses provider mocks. The external flag enables bounded Open-Meteo cases and an optional credentialed OpenAQ smoke test. The database flag enables guarded Neon development regressions and an environmental transaction that rolls back its test snapshots. Use the CLI for a small real persistence and export sample.

## Future research

Use station observations, with an explicit quality and representativeness review, as potential labels for monitored pollutants. Reanalysis and gridded forecasts can supply covariates at their documented resolution. Join features as of the prediction deadline using verifiable forecast issuance and valid timestamps. Use individual forecast runs for leakage-sensitive work and split evaluation geographically and temporally. Sparse stations, missing run metadata, and coarse grids limit claims about exposure at individual roads. No environmental model training occurs in this phase.
