# Phase 9 adaptive navigation verification

This engineering experiment uses the active Connaught Place directed pedestrian
graph, current eligible Open-Meteo forecast products, and **simulated** GPS
observations. It is not a mobile-device field trial. The isolated development
database guard is required; production data and private trips are not used.

## Reproduction

From the repository root:

```powershell
.\venv\Scripts\python.exe -m scripts.replay_navigation
.\venv\Scripts\python.exe -m pytest -q
```

The final 2026-11-26 replay and sanitized loopback HTTP evidence are preserved in
`data/raw/navigation-phase9-final-instrumented-20261126/`. Run the isolated Uvicorn navigation
ownership test with `ECONAV_LIVE_DB_TESTS=1` and
`ECONAV_LIVE_ENV_TESTS=1` set in the test process; it uses temporary accounts and
removes them in teardown. The default test suite does not enable live checks.

The replay seed is 9019, nominal spacing 20 m, interval 10 s, and reported
accuracy 5 m unless a scenario specifies noise or poor accuracy. It selects an
eligible real directed edge near the public study point and a connected reversible
branch where available. The scenario configuration and graph/route fingerprints
are exported with the aggregate results in
`data/raw/navigation-phase9-final-instrumented-20261126/`.
Reproducing the algorithmic GPS sequence does not make provider forecasts or
runtime latency byte-identical across dates.

## Methods and outcomes

Route-constrained observations are projected onto polyline segments with a
movement budget. Graph-wide candidates are checked with bounded directed
network-transition distance, including partial edges and legal reverse aliases.
Three distinct reliable off-route observations spanning at least 10 s confirm
deviation. The confirmed branch replay returned one automatic PURA replacement.
Forecast refresh uses one frozen timeline for the old remainder and replacement;
the genuine replay returned `unchanged_forecast`, so the route was retained.

Completed heat and PM concentration-time exposures use observation elapsed time
and the existing EHES/PURA methodology. Unsupported intervals remain unknown.
The stationary/pause scenario recorded 20 known and 25 unknown seconds; the
long-gap scenario recorded 45 unknown seconds. These are environmental proxies,
not measured personal heat dose or inhaled pollutant mass.

Eight bounded replay scenarios passed. The graph contained 2,804 nodes and
6,236 directed edges in the verified run. HTTP status and measured latency
samples are preserved in the exported JSON files. The rerun reports monotonic
mean, median, maximum, and sample count; p95 is emitted only for at least 20
samples. Candidate retrieval, transition validation, route projection, and
exposure accounting are timed separately. Provider-backed route search is a
combined measurement, while environmental adaptation evaluation has a separate
measurement. Inclusive service and component timings overlap and must not be
summed. The full default regression passed 163 tests with 21 opt-in skips; the
live navigation ownership/GPS HTTP test passed over loopback Uvicorn and the
environment live suite passed seven tests with one provider-key-dependent skip.

The study area is limited, OSM pedestrian access may be incomplete, pollution
forecasts have regional spatial resolution, EHES is experimental, and no trained
GeoAI model is approved for operational use. GPS accuracy, environmental
uncertainty, field behavior, and production-scale multi-worker performance remain
unvalidated. The prior Phase 8 static-versus-temporal benchmark remains unchanged;
this navigation replay does not claim PURA superiority.
