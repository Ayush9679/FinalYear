# Pedestrian routing baseline

Phase 6 reads the existing directed graph and risk snapshots. It neither contacts mapping providers nor stores routes. There is no migration. The graph cache keys include the study slug, immutable graph fingerprint, and algorithm version. A separate cache keys compact edge scores by graph and risk snapshot. Concurrent cache misses share a load. The request's snapping, traversal costs and preferences stay outside the cached graph.

## Snapping and search

Both coordinates must be finite WGS 84 points inside the selected dataset. The API uses the same indexed PostGIS geography candidate query as the geospatial nearest endpoint. It projects candidates into the graph's local metric CRS and finds positions inside their lines. It considers at most 12 directed candidates and five physical candidates at each end. Candidate pairs are checked in order of summed off-network distance. All objectives for a comparison use the first connected pair. [PostGIS ST_DWithin](https://postgis.net/docs/ST_DWithin.html)

Request-local start and finish arcs apportion each directed edge by its geodesic along-line fraction. An interior snap is shared with a reverse counterpart only when the existing graph supplies matching geometry, endpoint IDs and source way IDs. Separate crossings and parallel ways stay separate. A same-edge shortcut respects direction. Returned geometry preserves the original vertices between trimmed endpoints and uses longitude first. The original and snapped coordinates and off-network distances are separate fields. Snap proximity alone cannot establish a walkable connection from the supplied coordinates. Identical snapped endpoints can produce a zero-distance GeoJSON Point.

Shortest uses exact Dijkstra for the selected snap pair. Edge identity is stored in every predecessor label. With a uniform walking speed, fastest uses the same path. The length budget is the minimum of the configured absolute maximum and shortest distance multiplied by `1 + detour_percent / 100`. Environmental search tracks nondominated cost and distance labels, with at most 16 labels per node and a shared time deadline. A pruned search is explicitly marked limited. A reported environmental path always meets the budget. Diversification runs use physical-edge penalties and suppress duplicate routes and very similar alternatives (at least 95% of the shorter walk's physical edge distance). Requested routes and their shortest reference remain visible even when similar. [Dijkstra reference](https://networkx.org/documentation/stable/reference/algorithms/shortest_paths.html)

## Exposure and preferences

Traversal seconds equal network metres divided by walking speed in m/s. The default is 4 km/h. Heat exposure sums EHES multiplied by traversal minutes. PM2.5 and PM10 exposures sum their modeled concentrations multiplied by traversal minutes, in microgram-minutes per cubic metre. These integrations describe static modeled intensity over the walk. They have no physiological or inhaled-dose interpretation. Coverage is reported by distance and traversal time, with separate known-segment totals, known-segment means, maxima and missing lengths and durations.

Balanced costs use equal weights on EHES score-minutes divided by 100, PM2.5 concentration-minutes divided by 100, and minutes. Personalized mode normalizes heat, pollution and time priorities by their sum. Explicit overrides precede saved preferences, then defaults. Speed and the detour limit apply across modes. Phase 2 uncertainty and shade preferences remain inactive. No reservation, GPS trace or preference update occurs during routing.

A positive environmental weight requires that intensity on each selected traversal. The base graph remains intact for distance search. If no environmental route is found, the response can recommend the shortest reference and identifies the unavailable or limited objective. Complete-route totals remain null when traversals lack data. Relative reductions use matching complete totals on a single snapshot and are null for incomplete input or a zero baseline. Negative reductions are preserved. The uniform CAMS background makes lower-pollution and fastest equivalent when the snapshot covers the walk.

## Snapshot selection and limits

Use an explicit compatible risk snapshot ID or an exact offset-aware timestamp. With neither selector, the service selects the most recent current or forecast snapshot valid at or before now. Historical data requires explicit selection. Stale operational snapshots do not supply routing costs or exposure totals. The response retains snapshot provenance and freshness. No dynamic or arrival-time forecast interpretation is made.

Defaults are 100 m snap radius (capped by the existing geospatial setting), 5 km network distance, 500 route segments, 3 supplemental alternatives, 8 diversification searches, a 3-second shared CPU search deadline, four workers, three graph cache entries and six exposure cache entries. Public routing is limited to 12 requests per peer per minute. Operate under the supplied privacy-safe server settings and coordinated quotas if deploying multiple workers.

## Mobile API

All paths are under `/api/v1/routes`. Guests are supported. If a Bearer token is supplied it must be valid.

| Endpoint | Contract |
| --- | --- |
| GET `/modes` | Modes, required inputs, defaults, normalization and limits |
| POST `/compare` | Origin, destination, study slug, optional graph/snapshot/time selection and temporary preferences. Returns shortest reference, requested recommendation and a bounded set of distinct alternatives |
| POST `/optimize` | Same request schema. Select `shortest`, `fastest`, `heat`, `pollution`, `balanced` or `personalized` with `mode` |
| POST `/exposure` | Study and snapshot selection and up to 500 directed `edge_id` objects with optional `start` and `end` fractions. Edges must form a continuous walk |

Set `include_segments=true` to include directed fractions, geometries, and intensities. Select a single snapshot to keep comparisons reproducible. Status codes distinguish malformed input, unsupported coverage or connectivity, limits, and snapshot mismatch.

## Research benchmark

From the repository root in Windows PowerShell:

```powershell
$python = '.\venv\Scripts\python.exe'
& $python -m scripts.benchmark_baseline_routes --pairs 30 --seed 42 --snapshot <operational-fingerprint> --snapshot <historical-fingerprint> --output data/raw/routing
& $python -m pytest -q
$env:ECONAV_LIVE_DB_TESTS = '1'
& $python -m pytest -q tests/test_routing.py tests/test_routing_live.py
```

Use an operational snapshot that still passes the configured age policy. The benchmark accepts explicit bounded research pairs, graph version, speed, detour, modes and output directory. It otherwise samples in-bound public graph nodes with a fixed seed and includes an outside-coverage control. JSON and CSV retain coordinates only for those controlled research inputs. Compare matched pairs with complete coverage rather than comparing averages from different availability sets.

Independent observations are needed to validate local environmental accuracy. Missing mapped building heights and shade constrain heat interpretation. CAMS is a coarse background and the optional OpenAQ live check still requires a key. Later GeoAI may supply independently validated local estimates, and a future predictive algorithm can evaluate costs at expected edge arrival times. [OSM attribution and licensing](https://www.openstreetmap.org/copyright)
