# Production operations handover

## Local production-like stack

Compose starts an isolated PostGIS database, nonpersistent Redis, Mailpit, and
the API. Its `DATABASE_URL` is a non-resolving placeholder and the
runtime/migration URL is the Compose PostGIS service; it does not read protected
`.env` database values. The API, Redis, PostGIS, and Mailpit web UI bind only to
loopback ports 8000, 6379, 55432, and 8025. SMTP stays inside the Compose
network. Generate a temporary JWT key with
`python -c "import secrets; print(secrets.token_hex(32))"`, assign it to
`LOCAL_JWT_SECRET_KEY`, then run `docker compose up -d --build`.

Apply schema changes only against the isolated development endpoint, after
reviewing the migration and confirming the configured host:

```powershell
$env:ENVIRONMENT = "development"
python -m alembic upgrade head
```

The current schema head is `0005_account`. Production changes require a reviewed
migration, an approved backup or recovery checkpoint, manual human approval,
and a one-off release job targeting a separately confirmed direct database
endpoint. Never run migrations from API startup. No production migration or
deployment was performed.

## Runtime constraints

Redis is required for production distributed rate limits and navigation state.
Loss of Redis causes readiness failure, and guarded requests fail closed with
503. Navigation uses versioned JSON records, guest-token digests, ownership
checks, idle/absolute TTLs, capacity reservations, and renewable per-session
leases. Compose disables Redis AOF and RDB persistence. Production persistence
and backup policy must exclude navigation sessions and current GPS-related
state from permanent backups. Do not put NetworkX graphs in Redis.

Open-Meteo weather and air-quality series use validated versioned JSON entries
in a shared Redis cache. A sorted-set index bounds the cache to 512 entries by
default, with freshness TTL plus configured stale grace. A bounded Redis lease
coalesces cross-worker misses. On Redis failure, the existing bounded per-worker
environment LRU and request coalescing are used; provider concurrency, retry,
timeout, and rolling quota limits still apply. Stale data is returned only on a
transient provider failure and is marked stale. Other environmental station
caches and graph caches remain process local. Redis persistence is disabled in
the local stack; production cache data should retain its TTL and not enter
permanent backups.

Database pool defaults are five connections plus five overflow per process;
size the aggregate across processes below the provider connection limit.
Pooled PostgreSQL endpoints and migration engines use `NullPool`. SIGTERM is
handled by Uvicorn; Compose grants a 30-second drain window and lifespan closes
provider clients, routing, navigation, Redis, and SQLAlchemy resources.

## Account email

Verification and recovery use 32 cryptographically random bytes and persist
only SHA-256 digests. Verification expires after 24 hours; recovery expires
after one hour. Token consumption is atomic, resend invalidates previous
unconsumed tokens, and password reset revokes every active session and refresh
token. Recovery requests return the same 202 response for existing and unknown
accounts. Existing accounts migrate as `email_verified=false` and remain usable
while they verify; no current authenticated capability is gated by that flag.

Compose delivers only to Mailpit. Its UI binds to `127.0.0.1:8025` and the SMTP
port is not published. Production rejects the Mailpit backend and requires
`EMAIL_BACKEND=smtp`, an SMTP host, TLS, and an HTTPS `ACCOUNT_LINK_BASE_URL`.
Supply any SMTP credentials through the runtime secret manager. No external
email provider is configured or authorized, and no real message was sent.

## Backup and restore evidence

On 27 November 2026, the local disposable PostGIS recovery drill passed. It
created collision-checked source and target databases (source from
`template_postgis`, target from `template0`), applied the existing migration
chain through `0005_account` to the source, inserted synthetic account/session/
token records and a PostGIS polygon, created a custom-format `pg_dump`, and
restored it into the separate fresh target. Source and target both reported
Alembic revision `0005_account`; their 16 public table names and six synthetic
row counts matched. A restored PostGIS 3.5 query returned a point and positive
polygon area. All commands returned exit code 0. Only the two newly created
databases and the temporary dump were removed; cleanup passed.

Sanitized command and verification results are in
`data/raw/production-phase11-final/backup_restore.json`. The repeatable local
drill is `scripts/phase11_backup_restore_check.py`. No production database was
contacted.

For a future recovery drill, use a new disposable target and an approved backup:

```sh
pg_dump -Fc --no-owner --file=phase11.dump "$DISPOSABLE_SOURCE_URL"
createdb "$DISPOSABLE_RESTORE_URL"
pg_restore --no-owner --dbname="$DISPOSABLE_RESTORE_URL" phase11.dump
psql "$DISPOSABLE_RESTORE_URL" -c 'select version_num from alembic_version'
psql "$DISPOSABLE_RESTORE_URL" -c 'select postgis_version(), ST_AsText(ST_SetSRID(ST_MakePoint(77.2,28.6),4326))'
```

Use only an isolated destination for drills. Confirm the Neon account's
available point-in-time recovery and retention features before writing the
production recovery plan; account-specific capabilities were not checked.
PostgreSQL dumps do not include Redis sessions or environment cache values.

## Security and observability

Set explicit `TRUSTED_HOSTS`, `CORS_ORIGINS`, and a secret-manager-supplied
`JWT_SECRET_KEY`. The app does not trust forwarded client IP headers; place it
behind a proxy that preserves the direct peer address or implement a reviewed
trusted-proxy policy before relying on IP limits. Do not enable debug or public
API docs in production. Request logs contain route templates, request IDs,
status, and duration, and omit query strings and bodies.

`/health` is a process liveness check. `/ready` probes PostGIS and Redis.
`/metrics` exposes request counters and latency histograms by method, route
template, and status. Metrics are per process; scrape each worker or aggregate
them in the platform. Configure alerts and log retention before launch.

## Release gates still open

- Configure and authorize a real TLS email provider before public registration;
  local Mailpit delivery and message capture were verified.
- Validate production Redis TLS/ACL, ephemeral-key backup exclusions, external
  secret management, alerting, and trusted-proxy limits in the target runtime.
- Confirm approved recovery targets and account-specific Neon recovery features.
- Treat local route/auth/navigation performance results as bounded functional
  evidence, not hosting capacity claims.
