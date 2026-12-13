# EcoNav AI

EcoNav AI is a research-oriented backend for a future Android and iOS pedestrian navigation app. The research goal is to evaluate predictive, uncertainty-aware routing that balances walking distance and environmental exposure in data-sparse cities.

Phase 1 provides the FastAPI service, Neon PostgreSQL and PostGIS connectivity, versioned health contracts, structured request logging, and Alembic. Phase 2 adds authentication, device sessions, account management, and navigation preferences. Phase 3 integrates weather, modeled air quality, historical research data, and optional OpenAQ monitoring. Phase 4 adds versioned OSM pedestrian study datasets, geographic context, and spatial APIs. Phase 5 adds versioned environmental backgrounds, NOAA heat index, experimental road exposure scores, and map layers. Phase 6 adds static-snapshot pedestrian routing and environmental comparisons. Mobile clients remain planned.

Phase 9 adds ephemeral GPS navigation, directed topology-aware matching,
automatic deviation rerouting, forecast adaptation, and forecast-based journey
exposure accounting. The bounded simulated GPS replay uses the genuine Connaught
Place graph and exports aggregate research artifacts. Run it from the repository
root with `.\venv\Scripts\python.exe -m scripts.replay_navigation` after configuring
the guarded isolated development database. See [navigation methods](docs/navigation.md)
and [research replay methodology](research/methodology/adaptive_navigation.md).
The completed Phase 9 simulated replay, component performance breakdown, and
sanitized loopback HTTP evidence are preserved in
`data/raw/navigation-phase9-final-instrumented-20261126/`. The replay uses the real Connaught
Place graph but simulated GPS observations; it is not mobile field validation.

Phase 7 adds GeoAI research workflows and prediction APIs with regional fallback. The current pilot is below the independent data threshold for training and calibration. [GeoAI research guide](docs/geoai.md)

## Local setup

Use Python 3.12 with an isolated development Neon target or the disposable Compose PostGIS service. Never point local verification at the protected production URLs. Use the existing `venv` if present.

Windows PowerShell

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log --no-proxy-headers
```

Linux or macOS

```sh
python3.12 -m venv venv
./venv/bin/python -m pip install -r requirements-dev.txt
./venv/bin/python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log --no-proxy-headers
```

Keep an existing `.env`. If setting up a new checkout, copy `.env.example` to `.env` and supply the existing credentials locally. The app loads the repo-root file regardless of the working directory. Process environment variables override dotenv values. Complete the signing-key setup and apply the development migration before trying authentication.

| Setting | Default or use |
| --- | --- |
| `DATABASE_URL` | Required production URL. Used by the app only when `ENVIRONMENT=production`. Accepts pooled or direct. |
| `DATABASE_URL_DIRECT` | Optional production direct URL. Its host is also protected from local runtime and Alembic. |
| `MIGRATION_DATABASE_URL` | Separate direct non-production URL. Required for non-production runtime, opt-in checks, and online Alembic. |
| `ENVIRONMENT` | `development`, `testing`, `staging`, or `production`. Legacy values `dev`, `test`, and `prod` are accepted. |
| `PROJECT_NAME`, `SERVICE_NAME`, `VERSION`, `API_V1_PREFIX` | `EcoNav AI`, `econav-api`, `0.1.0`, and `/api/v1`. |
| `LOG_LEVEL`, `ECONAV_DEBUG` | `INFO` and `false`. Development debug enables application debug logging with the same public error policy. |
| `API_DOCS_ENABLED` | Enabled by default in development and testing. Supports explicit overrides. |
| `CORS_ORIGINS`, `TRUSTED_HOSTS` | JSON arrays. Default empty arrays disable browser CORS and trusted-host filtering respectively. Configure approved public hosts for deployment. |
| `DB_CONNECT_TIMEOUT`, `DB_READINESS_TIMEOUT`, `HTTP_TIMEOUT` | 5, 8, and 10 seconds respectively. |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT`, `DB_POOL_RECYCLE` | 5, 5, 5 seconds, and 300 seconds for direct runtime connections. |

TCP connections to remote PostgreSQL verify the certificate chain and hostname with a bundled public CA store. Neon URL options `sslmode` and `channel_binding` are parsed separately from the asyncpg URL. A verified TLS context governs the transport. The libpq-style channel-binding setting does not configure asyncpg SCRAM channel binding. Local isolated TCP targets can explicitly request `sslmode=disable`.

A Neon pooled URL uses PgBouncer's transaction pooling and protocol-level prepared statement support. SQLAlchemy opens connections on demand with `NullPool`. Direct runtime connections use SQLAlchemy's bounded pool with checkout health checks. Migration connections use direct URLs and `NullPool`. [Neon connection pooling](https://neon.com/docs/connect/connection-pooling)

## API and mobile clients

| Endpoint | Contract |
| --- | --- |
| `GET /` | Project name, version, and API prefix. |
| `GET /health` | Process liveness, independent of database availability. |
| `GET /ready` | Read-only PostgreSQL and PostGIS checks. Returns 200 when ready and a structured 503 when unavailable. |
| `GET /api/v1/health` | Stable mobile response with `status`, `service`, and `version`. |
| `GET /docs`, `GET /redoc`, `GET /openapi.json` | API documentation and schema when enabled. |

Swagger is at [localhost:8000/docs](http://localhost:8000/docs). Business responses use JSON and conventional HTTP status codes. An error body carries an `error` object containing `code`, `message`, and `request_id`. The same ID appears in `X-Request-ID`. Future timestamps use UTC ISO 8601, distances use meters, and any future collection endpoint should document its bounded page size and cursor contract. Keep payloads small and version breaking contracts under a new API prefix.

For a physical phone on a trusted LAN, replace `127.0.0.1` in the startup command with `0.0.0.0` and use `http://<development-machine-LAN-IP>:8000/api/v1` on the device. If trusted hosts are configured, include the LAN host. Keep this listener private. Browser CORS settings apply to browser clients. Android emulators can ordinarily reach the host via `10.0.2.2`.

Authentication accepts bounded fields in small JSON bodies. Configure a request body-size limit at the reverse proxy before running the API publicly. Disable raw Uvicorn access logs as in the examples. The app logs request IDs, methods, route templates, status codes, and durations without headers, query strings, request bodies, or exception messages.

## Authentication and user management

See the [authentication guide](docs/authentication.md) for signing-key setup, endpoint contracts, registration and login examples, token rotation, account and device management, preference validation, and public deployment limitations.

## Environmental data

The [environmental data guide](docs/environmental_data.md) covers guest endpoints, provenance, provider terms, cache policy, and historical ingestion. The [research guide](research/README.md) describes dataset reproducibility. Provider grids do not establish street-level accuracy.

## Geospatial study data

The [geospatial guide](docs/geospatial.md) explains bounded OSM ingestion, PostGIS storage, mobile GeoJSON queries, and research export.

## Heat and exposure layers

The [heat-risk guide](docs/heat_risk.md) covers NOAA heat index, the experimental EHES methodology, read-only GeoJSON endpoints, and research exports. The display grid preserves coarse environmental provenance.

## Pedestrian routing

The [routing guide](docs/routing.md) describes directed pedestrian routing, snapshot constraints, exposure comparisons, guest APIs, and the research benchmark.

## Tests and code quality

In PowerShell, set `$python = '.\venv\Scripts\python.exe'` and run the following.

```powershell
& $python -m pip check
& $python -m ruff check .
& $python -m ruff format --check .
& $python -m pytest
```

On Linux or macOS, use `./venv/bin/python` with the same module arguments. Default tests use controlled dependencies and require no database access. Opt into live checks on the development branch after applying the migration. These check readiness and PostGIS and exercise authentication with temporary accounts, including concurrent requests. Test accounts are uniquely named and removed by the fixtures. The end-to-end test starts Uvicorn on loopback and exercises the actual HTTP API.

```powershell
$env:ECONAV_LIVE_DB_TESTS = '1'
& $python -m pytest -m live -s
Remove-Item Env:ECONAV_LIVE_DB_TESTS
```

Unix equivalent is `ECONAV_LIVE_DB_TESTS=1 ./venv/bin/python -m pytest -m live -s`.

## Migrations

`alembic.ini` locates the migration environment. `app.core.database.Base` owns the SQLAlchemy naming convention. Revision `0001_auth` creates authentication and preference tables. Revision `0002_environment` adds normalized environmental research snapshots. Revision `0003_geospatial` adds versioned spatial datasets and the pedestrian network. Revision `0004_risk` adds versioned environmental risk snapshots. Revision `0005_account` adds email verification state and single-use account tokens. Import future model modules in `alembic/env.py` so their tables register on the shared metadata. Use SQLAlchemy `Uuid` for UUID identifiers where appropriate and `DateTime(timezone=True)` with UTC-aware values for timestamps.

Use a separately provisioned development or test endpoint with PostGIS available. Set `MIGRATION_DATABASE_URL` to that endpoint's direct connection string. Online commands reject staging and production environments, pooled targets, and hosts matching either configured runtime connection. Local runtime uses the same isolated target and fails at startup when the target is missing, pooled, or matches a protected host. Keep the existing production URLs in place. Independently check branch identity before supplying a migration target. Review every generated revision, especially spatial changes and any destructive SQL.

```powershell
& $python -m alembic heads
& $python -m alembic upgrade head --sql
# Apply the current revision on the configured isolated development target
& $python -m alembic upgrade head
& $python -m alembic current
& $python -m alembic check
```

Validate downgrades only on a disposable target or when the affected tables are demonstrably empty. A downgrade to `0001_auth` removes environmental research snapshots. A downgrade to base also removes the authentication tables.

Autogenerate excludes reflected objects absent from matching application metadata, which protects PostGIS and other unmanaged objects from inferred drops. Review removals as explicit revisions. No PostGIS installation or upgrade is included.

## Docker

```powershell
$env:LOCAL_JWT_SECRET_KEY = (python -c "import secrets; print(secrets.token_hex(32))")
docker compose up -d --build
docker compose run --rm api python -m alembic upgrade head
```

Compose uses isolated local PostGIS, Redis and Mailpit services and a non-resolving database comparison placeholder; it does not consume database URLs from `.env`. API, Redis, PostGIS and Mailpit web ports bind only to loopback. The image runs as UID 10001. Mailpit captures local account messages; no external email provider is configured. For environment variables and release constraints, see [deployment operations](docs/production_operations.md).

## Architecture and research conventions

- `app/main.py` assembles the modular monolith and owns the async engine and shared HTTPX client lifecycle.
- `app/api/v1/` holds API routes and public contracts. `app/core/` owns settings, database sessions, logging, request middleware, and error handling. Add model, schema, repository, service, and provider modules as features require them.
- Store geographic coordinates in WGS 84 (EPSG:4326). GeoJSON positions are longitude then latitude. Validate finite longitude in ?180 to 180 and latitude in ?90 to 90. Use Geometry with an explicit SRID for spatial shapes. Use Geography or an appropriate projected CRS for metric calculations, and consider GiST indexes based on query patterns.
- Future provider adapters should preserve provenance, measured or forecast timestamps, forecast issuance and validity times, spatial resolution, units, quality flags, and uncertainty estimates. Distinguish measured, forecast, estimated, and simulated data in storage and API contracts. Report resolution and limitations with any exposure inference.
- Version models, datasets, and routing algorithms. Record code revisions, data snapshots, evaluation splits, seeds, and parameters. Define reproducible routing benchmarks and compare against explicit distance and exposure baselines before making performance or resolution claims.
- Upcoming work covers environmental modeling and evaluation, route optimization, and mobile integration. Those capabilities are outside this foundation.
# Phase 11 local production-readiness

Local Docker/Compose, Redis-backed shared rate limiting, security and operator
handover docs are in place. Navigation uses versioned Redis state and per-session
leases, with multi-worker local verification. Email verification, password
recovery, shared environmental response caching, and local backup/restore were
implemented and verified. Start with [deployment](docs/deployment.md),
[security](docs/security.md), and [provider terms](docs/provider_terms.md).

