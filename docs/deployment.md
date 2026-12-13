# Deployment preparation

The local Compose stack runs an API process plus Redis, Mailpit, and an isolated
PostGIS database. API, Redis, PostGIS, and Mailpit UI ports bind only to
`127.0.0.1`; SMTP is internal to Compose. Set a temporary
`LOCAL_JWT_SECRET_KEY` in the shell before starting Compose. Production and
development database values from `.env` are not used by this stack. Redis
session transactions, account email capture, rate limits, and environmental
cache sharing have been verified across API workers. The local Mailpit backend
is forbidden in production; production requires TLS SMTP and an HTTPS account
link base. See the [account operations](production_operations.md#account-email)
and [security](security.md) docs.
See [production operations](production_operations.md) for setup, migration,
backup, pool sizing, and release constraints.

CI runs Ruff and the default pytest suite without secrets or deployment steps.
No cloud resources, public endpoints, or deployment credentials are configured
by this repository. The image runs as UID 10001, receives SIGTERM through the
init process in Compose, and has a loopback liveness health check.
