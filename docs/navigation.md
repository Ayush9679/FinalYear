# Automatic deviation rerouting

An accepted GPS update is first projected onto all planned route segments. A
segment is eligible only if its progress change is within the observed movement
budget (3 m/s times elapsed seconds plus 50 m, capped at 500 m). When reported
horizontal accuracy is at most 50 m and the location is farther than 30 m plus
the reported accuracy from that route, or the route segment jump is implausible,
the navigation service requests bounded
PostGIS candidates from the existing pedestrian graph. Candidate eligibility
uses directed partial-edge network distance when a prior reliable edge and fraction
are known. Opposite directed representations of one physical road are evaluated
before selecting its candidate; the choice uses observed movement bearing when
topology context is absent. A legal reverse representation can connect a partial
position back toward its origin node. An ambiguous candidate or a poor accuracy report cannot confirm a
deviation. The matcher is heuristic, not a calibrated probability.

Automatic rerouting requires three distinct, reliable graph matches outside
the route, with at least ten seconds between the first and confirming
observation. These are provisional engineering thresholds, configured by
`NAVIGATION_OFF_ROUTE_DISTANCE_METERS`,
`NAVIGATION_OFF_ROUTE_CONFIRMATIONS`, and
`NAVIGATION_OFF_ROUTE_MIN_SECONDS`. The 30 m base tolerance and 10 s window
limit GPS jitter and single point errors; device field testing is pending.
Duplicate, stale, and out-of-order observations do not advance confirmation.

The confirmed match becomes the origin of the existing PURA route request.
Destination and request preferences remain unchanged. A successful replacement
increments the route revision once, resets the deviation counter, and updates
maneuvers. Failure retains the previous route and exposes a `failed:<code>`
rerouting status. Automatic attempts use a monotonic 30 second cooldown,
configured by `NAVIGATION_REROUTE_COOLDOWN_SECONDS`. Manual requests do not
use that cooldown. A per-session async lock protects GPS acceptance and route
replacement; PURA runs outside the lock and its result is rejected if the
session or route revision has changed incompatibly.

Sessions and the latest reliable match are stored as versioned ephemeral Redis
records when Redis is configured. API operations acquire and renew a per-session
lease, reload the current revision, and write only while the lease token still
matches. Guest tokens are stored as SHA-256 digests. A gap over 30 s allows
position reacquisition without assuming an intervening traversal. Sessions are
not persisted as location histories. Without Redis, the development fallback
is process memory and is not suitable for multiple workers. These synthetic
tests do not establish field GPS accuracy:

## Environmental forecast adaptation

Active sessions check the shared cached Open-Meteo weather and CAMS air quality
forecasts no more frequently than every 600 seconds, configured by
`NAVIGATION_FORECAST_REFRESH_SECONDS`. A paused or completed session does not
refresh. Stale, invalid, missing, or unchanged forecast bundles retain the
current route. Provider failures are exposed as a nonfatal forecast status.

For a changed eligible bundle, the service reconstructs the untraversed
directed edge fractions from the latest reliable route match. It evaluates
those fractions and a fresh PURA candidate using the same frozen timeline and
one-minute midpoint exposure integrator. The active heat, PM2.5 and travel
time weights use PURA's normalization. Missing required exposure makes the
comparison unavailable. A replacement requires at least 5% lower objective
cost (`NAVIGATION_ENV_MIN_IMPROVEMENT_PERCENT`), no more than 15% extra walking
time (`NAVIGATION_ENV_MAX_EXTRA_TIME_PERCENT`), and a distinct edge sequence.
These thresholds are provisional engineering choices, not health guarantees.

The evaluation reserves a per-session operation token. Forecast retrieval and
PURA search run outside the session lock; the result is applied only if the
session remains active with the same route revision and accepted location.
The reason is `environmental_adaptation`. A failed or stale evaluation leaves
the existing route and revision intact. Environmental refresh and confirmed
deviation rerouting share the operation reservation to avoid simultaneous
replacements.

```powershell
.\venv\Scripts\python.exe -m pytest tests\test_navigation_deviation.py tests\test_navigation_transition.py -q
```

## Cumulative journey exposure (Phase 9C)

Navigation responses include `accumulated_exposure` and a separate
`remaining_predicted_exposure`. Completed values are forecast-based proxies:
experimental EHES-min and PM2.5/PM10 concentration-time in µg·min/m³. They
are neither measured personal exposure, inhaled dose, nor a clinical heat dose.
The heat score uses the existing `ehes-baseline-v1` risk components, geographical
edge context, and PURA's one-minute midpoint temporal integrator. The response
identifies `journey-exposure-v1` as the accounting methodology.

The first reliable observation establishes the accounting reference. Subsequent
accepted observations can be reconstructed when accurate (at most 20 m),
unambiguous, no more than 30 seconds apart, and projected onto contiguous
directed traversals of the active route. The 30-second maximum is configured by
`NAVIGATION_EXPOSURE_MAX_GAP_SECONDS` and needs field validation. Actual
observation elapsed time is distributed over the reconstructed traversal lengths;
the exact intermediate edge crossing times were not observed. Same-edge jitter
within reported accuracy is treated as stationary and still accrues exposure.
Ambiguous alternatives, reverse travel, disconnected traversals, implausible
speed, poor accuracy, and longer gaps remain unknown. The initial time before
the first observation is untracked. Paused time is included as unknown when the
session resumes or ends; no movement is inferred across a pause.

`known_partial_totals` reports estimated supported intervals only.
`complete_journey_totals` is null per objective when any tracked time lacks that
objective. Per-objective known and unknown seconds and coverage percentages
allow heat to be missing while PM2.5 is available. `last_interval` is a bounded
diagnostic, and `forecast_provenance_seconds` records the bundle fingerprint for
completed estimates. No raw GPS history or interval collection is retained.
Duplicate and out-of-order observations do not advance accounting. The existing
session lock prevents overlapping requests from counting the same interval.

Reroutes retain cumulative accounting and clear the prior route match, so the
first unsupported route-crossing interval is unknown. Forecast refresh retains
completed estimates and clears that reference when switching bundles; a new
bundle applies only to later reconstructable intervals. The separately labeled
remaining prediction evaluates untraversed planned fractions with the current
eligible timeline and planned walking speed. It can be unavailable when the
forecast horizon or route context is insufficient. Regional PM forecasts and
geographical proxies do not establish street-level personal accuracy.

Synthetic numerical checks: a 30-second interval at EHES 60 and PM2.5 120
produced 30 EHES-min and 60 µg·min/m³; a stationary 20-second interval produced
20 EHES-min and 40 µg·min/m³. The dedicated Phase 9C fixture suite passed 16
tests, including an exact multi-stage journey and reroute/forecast continuity.
The complete default suite passed 162 tests with 21 opt-in skips. The opt-in
development and provider suite passed 17 tests with 3 skips; the additional
authenticated navigation HTTP ownership test passed separately.

## Phase 9D replay and HTTP contract

Run the bounded replay with `python -m scripts.replay_navigation` from the
repository root. It first checks the isolated development database guard, then
uses the active Connaught Place pedestrian graph and provider forecasts. GPS
observations are generated with seed 9019; they are simulated, not field
measurements. The replay-only clock changes navigation time inside that process
without weakening production timestamp validation. Aggregate artifacts are in
`data/raw/navigation-phase9/`; simulated coordinate sequences and guest tokens
are not exported. Forecast values and timings may change on a later run.
`--seed`, `--spacing-m`, `--observation-seconds`, `--jitter-m`, `--accuracy-m`,
and `--walking-speed-kmh` allow bounded replay sensitivity runs; the default
values and public route endpoints are exported in `replay_config.json`.

The verified graph had 2,804 nodes and 6,236 directed edges. Eight scenarios
passed: normal navigation and arrival, seeded GPS noise, manual rerouting,
genuine forecast refresh (route retained as `unchanged_forecast`), a genuine
connected branch with three graph-wide matches and one automatic reroute,
duplicate/poor-accuracy/terminal handling, stationary pause/resume, and a
45-second GPS gap. Stationary accounting retained 20 known seconds and 25
unknown seconds; gap accounting retained 45 unknown seconds. The branch scenario
used `fastest` mode because the current regional forecast bundle did not supply
a feasible balanced replacement from that branch. This is a recorded route
availability result, not evidence of model superiority.

The HTTP replay returned 200 for health, readiness, docs, OpenAPI, navigation
creation, state, instructions, location, manual reroute, pause, resume and end.
Missing guest credentials returned 404, out-of-order GPS and terminal resume
returned 409, and invalid location input returned 422. On start the API provides
route geometry and a route revision. Later responses retain that geometry for
backward compatibility and add a state revision, accepted observation time,
reported accuracy, matching method and eligibility, current/next instruction,
remaining distance and walking duration, ETA, forecast status, completed exposure,
and separate remaining predicted exposure. Clients should replace cached geometry
and instructions when `route_revision` changes. Arrival currently requires
at least 98% route progress, an eligible on-route match, accuracy at most 20 m,
and a snap within the greater of 10 m and reported accuracy. This is an engineering
arrival rule; inaccessible parallel-path detection still depends on graph matching
and needs mobile field validation.

The in-memory session store is bounded to 256 sessions and expires sessions after
four hours. Expired sessions are removed when accessed or before new creation.
Cancelled sessions remain available for their final summary until expiry.
The final instrumented rerun is preserved at
`data/raw/navigation-phase9-final-instrumented-20261126/`. Its performance report separates
candidate retrieval, directed transition validation, route-constrained matching,
exposure accounting, forecast adaptation evaluation, route searches, session
creation, manual/automatic reroutes, and forecast-series cache hits and misses.
Across 42 forecast-series calls, misses averaged 265.70 ms (median 203.01 ms,
maximum 732.50 ms; n=14) and warm hits averaged 0.03 ms (n=28). Inclusive
HTTP/service timings overlap
component timings as identified in `timing_notes`; do not add them together.
The loopback Uvicorn ownership and guest GPS HTTP results are in
`http_live_verification.json`; the replay's broader route lifecycle uses ASGI
transport. All eight simulated replay scenarios passed on the verified 2,804 node,
6,236 directed-edge graph. This small single-process run does not establish production-scale
performance. The final default suite passed 163 tests and skipped 21 opt-in tests;
the opt-in navigation HTTP test passed against the isolated development database.
