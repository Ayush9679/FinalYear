# PURA: forecast-based experimental pedestrian routing

`pura-v1` is a bounded no-wait, time-discretized multi-label search primitive.
Each label keeps cumulative cost, distance and forecast-time arrival state;
therefore a later arrival is not discarded merely because it reaches the same
node. Arrival times are bucketed at the configured time step, and both the
number of labels per state and total expanded labels are bounded. Results are
approximate candidates, not a claim of globally optimal continuous-time Pareto
routing.

For each traversed directed edge, environmental intensities are evaluated at
one-minute midpoint integration samples. Provider-hour values are linearly
interpolated only inside the available forecast timeline; values outside the
timeline or missing provider fields remain unavailable and are never replaced
with zero. Heat is the existing experimental EHES formulation, rebuilt from
provider weather/radiation and the edge's mapped-geography proxy. Pollution is
reported as concentration-time exposure in µg·min/m³, not inhaled mass.

No approved GeoAI model or calibrated prediction interval currently exists.
Consequently uncertainty is inactive in operational PURA and a future API must
state `uncertainty_unavailable`; research-only model outputs cannot enter the
route cost. Current source-scale pollution values remain regional modeled
backgrounds and do not establish street-level variation.

## API and operating constraints

`GET /api/v1/routes/pura/status` reports the active limits and inactive
uncertainty objective. `POST /api/v1/routes/pura/optimize` and `/compare`
accept the standard journey fields plus an offset-aware `departure_time`.
`POST /api/v1/routes/pura/departure-times` samples a bounded departure window;
the result is the best eligible sampled departure, not a continuous-time
optimum. All candidates use the same request-local provider series and no
intentional intermediate waiting is allowed.

The service obtains one weather and one air-quality forecast series at the
origin and freezes their common valid timestamps before graph search. This
avoids requests per edge and ensures every candidate in a route comparison uses
the same provider bundle. A request outside forecast coverage is rejected or
reported unavailable rather than extrapolated.

## Operational response behaviour

The optimization response carries snapped endpoints, the shortest-network
reference route, configured distance budget, route geometry, ordered directed
edge identifiers, source provenance, and the frozen forecast fingerprint.
Environmental totals are `null` whenever any integration interval for that
metric is unavailable; they are never presented as complete route totals. The
reference and forecast-aware route use the same frozen timeline.

`/pura/compare` returns that reference alongside the predictive candidate. It
does not claim an exhaustive Pareto frontier: any returned alternative is only
a valid bounded-search candidate. `/pura/departure-times` fetches a provider
timeline once for the whole requested sample window and reuses it for every
candidate. It selects the sampled candidate with the lowest integrated
experimental heat exposure (then distance as a deterministic tie-break).
Waiting before departure is not added to walking exposure, and the result is
not a continuous-time optimum.

The no-wait policy also rejects an expansion that revisits a node already on
the active path, preventing a cycle from acting as artificial waiting for more
favourable conditions. The time buckets and label caps remain explicit search
approximations. Provider hourly state variables are linearly interpolated for
midpoint samples; accumulated variables are not used by PURA.

## Reproduction

```powershell
.\venv\Scripts\python.exe -m pytest tests\test_pura.py tests\test_routing.py -q
.\venv\Scripts\python.exe -m ruff check app tests scripts
```

Live Connaught Place routing and benchmark runs require the separately guarded
development database and live provider access. Run them only against that
isolated endpoint; PURA itself does not persist route requests or overrides.

## Comparable static-versus-temporal benchmark

The earlier Phase 6 snapshot totals are not compared numerically with PURA:
they represent a different environmental time model. The comparable benchmark
instead selects a static route by freezing each edge intensity at departure,
selects a PURA route from the complete same forecast timeline, and then
evaluates both already-selected paths using the same PURA one-minute midpoint
integrator. The graph, snapped endpoints, walking speed, detour budget,
forecast bundle, missing-data rule, and normalization scales are shared.

The executed Connaught Place experiment used graph fingerprint
`4ccca2676cd67ea245fa7db780b1c63768abdb4824116730c7acf3e57c0b0075`, 30
Phase 6 public pairs, a 25% detour budget, and three reproducibly selected
forecast periods (first usable, midpoint, and final usable hour). It produced
222 matched objective comparisons: 72 heat, 78 pollution, and 72 balanced.
All 222 static-selected and temporal-selected paths were identical, so every
common-evaluator heat and PM2.5 difference was zero. Twelve comparisons were
unavailable, with disconnected and outside-coverage controls retained. This is
an honest result for this graph and forecast bundle, not evidence that temporal
routing is generally ineffective.

Reproduce with:

```powershell
$env:PYTHONPATH='.'
.\venv\Scripts\python.exe scripts\benchmark_pura_comparable.py --limit 30
```

The results live under `data/raw/routing-phase8/comparable-benchmark/`. They
remain a forecast-background experiment: CAMS is coarse regional modelling,
EHES is experimental, street-level accuracy is unvalidated, all GeoAI models
remain rejected, and calibrated uncertainty optimization is unavailable.
