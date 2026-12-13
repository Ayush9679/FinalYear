# Mobile API integration

The API uses JSON, UTC timestamps, and versioned routes below `/api/v1`. The
OpenAPI document is available at `/openapi.json` in development and testing.
Production documentation is disabled unless explicitly enabled.

## Authentication

`POST /auth/register` and `POST /auth/login` accept the Pydantic `Registration`
and `Login` request models in `app/schemas/auth.py` and return `Tokens`.
Store access and refresh tokens in the platform secure credential store. Send
the access token as `Authorization: Bearer <token>`. Refresh with
`POST /auth/refresh`; rotate the refresh token atomically and discard its old
value. `POST /auth/logout` revokes the current device session. The current
service records email verification and supports password recovery. New accounts
report `user.email_verified=false` until the owner verifies the address. A
signed-in user can request another message with `POST
/auth/resend-verification` (202). Submit its token to `POST /auth/verify-email`
as `{"token":"<email token>"}`; success returns 204. Tokens are single-use and
expire after 24 hours.

For recovery, call `POST /auth/forgot-password` with
`{"email":"walker@example.com"}`. It always returns 202 regardless of account
existence or local delivery state. Submit the emailed token and a new password
of at least 15 characters to `POST /auth/reset-password`; success returns 204.
Invalid or expired tokens return 400 and weak passwords return 422. A successful
reset revokes all existing access and refresh sessions, so the user must sign
in again. Keep email tokens out of analytics and logs.

Email verification is recorded but does not currently gate login, guest
navigation, or other authenticated routes. Keep guest navigation available
without requiring an account.

`GET /users/me` returns the current profile. `GET` and `PATCH
/users/preferences` expose persisted `UserPreferences`; include the bearer token
on both. See OpenAPI for exact allowed preference values.

## Coverage, environment and maps

Use `GET /geospatial/study-areas`, `/geospatial/study-areas/{id}`, and
`/geospatial/coverage` to discover active ingested areas and available time
coverage before requesting routes or map layers. Environmental data is served
from `GET /environment/current`, `/environment/forecast`,
`/environment/weather/forecast`, and `/environment/air-quality/forecast`.
These are provider/cache-backed read endpoints and can return unavailable
responses; preserve provider/status metadata and freshness fields.

Heat layers are `GET /risk/layers`, `/risk/heatmap`, `/risk/pollution-map`, and
`/risk/road-exposure`. Route comparison uses `POST /routes/compare`; constrained
PURA requests use `POST /routes/pura/optimize`, and PURA comparison uses
`POST /routes/pura/compare`. Request models are `Journey` and `PuraJourney` in
`app/schemas/routing.py`; risk responses are in `app/schemas/risk.py`. Route
results include attribution, snapshot and limitation fields; preserve those in
the UI. See [provider terms](provider_terms.md) before selecting a basemap.

## Live navigation

Start with `POST /navigation/sessions` using the `Start` schema:

```json
{
  "origin": {"latitude": 12.97, "longitude": 77.59},
  "destination": {"latitude": 12.98, "longitude": 77.60},
  "study_area": "study-area-slug",
  "mode": "balanced",
  "preferences": {}
}
```

The response contains `session_id`, `state_revision`, `route_revision`, route
geometry and instructions. Anonymous sessions receive a one-time
`session_access_token`; keep it in secure local storage and send it as
`X-Navigation-Token` on every session request. Authenticated sessions are bound
to the bearer identity and do not use that token.

Submit foreground location updates to
`POST /navigation/sessions/{session_id}/location` with
`latitude`, `longitude`, `observed_at` (RFC 3339 with timezone), `accuracy_m`,
and a monotonically increasing optional `sequence`. Duplicate sequence values
are idempotent. Retry out-of-order conflicts only after fetching current state.
Use `GET /navigation/sessions/{session_id}` after reconnect, and compare both
revision values before applying an asynchronous response. Route replacements
increment `route_revision`; every accepted state change increments
`state_revision`. Pause/resume/end via
`POST /navigation/sessions/{session_id}/{pause|resume|end}`. Use returned route
geometry and maneuver instructions; the server does not guarantee background
location delivery or field-tested GPS accuracy.

Raw submitted GPS is used to update route progress and exposure accounting, but
the service does not keep a GPS observation history. Redis retains bounded
current matched-position state with an idle and absolute TTL. Workers sharing
the configured Redis namespace can retrieve and mutate the same session. A
Redis restart or TTL expiry removes sessions; an API worker restart does not.
The synthetic cross-worker integration check verifies shared retrieval,
revision updates, terminal-state handling, and guest-token ownership.

## Error handling

Errors use `{ "error": { "code", "message", "request_id" } }`. Respect
`Retry-After` on 429 responses, preserve `X-Request-ID` for support, refresh
credentials after 401, and fetch state after a 409. Do not log bearer tokens,
navigation tokens, or location request bodies in mobile telemetry.
