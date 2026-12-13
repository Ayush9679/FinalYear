# Environmental exposure and risk layers

Phase 5 joins Phase 3 provider backgrounds to an immutable Phase 4 study-area graph. The generation CLI selects the active geospatial snapshot by default and accepts a pinned geospatial fingerprint. It samples one representative WGS 84 point inside the study area. All edges and cells share each selected provider background. No additional weather or pollution sample is requested for an individual road segment.

## Heat index and EHES

The source air temperature and relative humidity remain visible. The heat-index service converts Celsius to Fahrenheit, applies the NOAA Weather Prediction Center preliminary formula, and averages its result with air temperature. When that average reaches 80 °F it uses the Rothfusz regression with the documented dry-air and humid-air adjustments when applicable. The final value is converted to Celsius. The derivation uses shade and light-wind assumptions. Its method ID is `noaa-wpc-heat-index-v1`.

EcoNav gates inputs to a conservative operational envelope. Air temperatures below 50 °F or above 112 °F, regression inputs below 80 °F, regression inputs above 100 °F with humidity above 60%, and computed heat indexes above 130 °F produce an unavailable value. These are local guards against extrapolation. Non-finite values and invalid humidity are rejected. Missing values remain null. The regression result carries separate NWS chart bands at 80, 90, 103, and 125 °F. The preliminary branch is flagged below regression applicability. NOAA's example of 96 °F at 65% relative humidity gives approximately 121 °F. [NOAA equations](https://www.wpc.ncep.noaa.gov/heat_index/details_hi.html), [NWS heat index and example](https://www.weather.gov/safety/heat-index), [NWS chart categories](https://www.weather.gov/ama/heatindex)

EHES is the **experimental EcoNav Heat Exposure Score**, version `ehes-baseline-v1`. It has no medical or statistical calibration. Its fixed normalization and default weights are:

| Component | Bounded normalization | Weight |
| --- | --- | --- |
| Thermal | Clamp `(NOAA heat index °C - 26) / (45 - 26)` to [0, 1] | 0.60 |
| Solar | Clamp `shortwave radiation W/m² / 800` to [0, 1] | 0.25 |
| Geography | `1 - mapped_green_area_fraction` within the existing 50 m edge buffer | 0.15 |

The sum of the three weighted components multiplied by 100 yields EHES. These ranges and weights establish a repeatable baseline anchored to thermal conditions, with separate terms for background sun and mapped greenery context. Heat-index and solar components are shared across the whole study area. Mapped greenery can vary by edge. Zero mapped greenery means no match in the input map, with unknown OSM completeness. Boundary-truncated buffers invalidate the geography term. Building density and levels do not determine the score. Solar is the provider's reported current or hourly shortwave flux at its model scale, including any applicable preceding-interval averaging. A reported zero yields a zero solar term, including nighttime. No street-specific shade or temperature adjustment is made.

All three inputs are required even when a configured weight is zero. When a component is missing, EHES is null and available component contributions remain visible. There is no partial numerical score or implicit redistribution. Labels use inclusive upper bounds: 0–25 lower, above 25 through 50 moderate, above 50 through 75 higher, above 75 through 100 very high. These are visualization bins. The lower bin carries no safety guarantee.

## Time, provenance, and quality

Current inputs are nearest to the requested time. Forecast requests use nearest hourly valid time up to 70 hours ahead. Selection permits offsets up to 30 minutes, breaks ties toward the earlier sample, and performs no temporal interpolation. Requested and valid times, signed offsets, retrieval times, provider coordinates, model metadata, and known run initialization and lead time are preserved. Stale cache entries and sufficiently old current inputs cannot supply values to new snapshots. Public reads can still display a stored snapshot marked stale.

Historical modes explicitly select ERA5 reanalysis, a stitched historical forecast, or an individual archived run with a known UTC initialization. Stitched series have unknown issue time. Reanalysis and stitched data cannot establish what was known by a forecast decision deadline. A Single Runs request requires initialization at or before the requested time. Historical pollution remains unavailable in this workflow. Current CAMS is never substituted into a historical snapshot.

CAMS Global pollutant concentrations retain their modeled classification and approximate **45 km** native grid spacing. The published CAMS output is displayed unchanged across the study cells. PM2.5 and PM10 retain mass-concentration units. US and EU AQI retain their separate standards. Optional OpenAQ station observations remain available through the existing Phase 3 station API and are separate from CAMS. [Open-Meteo Air Quality](https://open-meteo.com/en/docs/air-quality-api), [Historical Forecast](https://open-meteo.com/en/docs/historical-forecast-api), [Single Runs](https://open-meteo.com/en/docs/single-runs-api)

Complete edge quality requires all EHES inputs and PM2.5 and PM10. Partial quality means some inputs are missing. A valid EHES can coexist with partial overall quality when pollution is missing. Unavailable means no usable EHES components or complete PM background. The summary separates score availability from overall data quality. Quality flags describe data coverage, boundaries and freshness. They are not calibrated uncertainty intervals.

## Grid and persistence

A globally anchored square lattice in the study's metric CRS supports 50, 100, and 250 m cells. Cells are clipped to the study boundary, retain their effective area, and are exported in EPSG:4326 with longitude first. Equal forward and reverse geometries are processed once, while every directed edge ID is retained. The grid score is weighted by physical line length intersecting the cell. Border-coincident line pieces are assigned to the first deterministically ordered cell. Empty cells have null EHES, while background layers can still show their shared provider sample. Each cell includes contributing counts and lengths. No smoothing or spatial interpolation is applied. A grid's display spacing does not establish environmental accuracy.

Revision `0004_risk` adds `risk_snapshots`, `road_edge_exposures`, and `risk_grid_cells`. Environmental inputs and their fingerprints are immutable snapshot metadata shared by all roads and cells. Road geometry is read from the referenced Phase 4 edge. Composite foreign keys ensure the road and risk snapshot belong to the same graph. The snapshot fingerprint includes the graph, mode, time, selected source data and provenance, algorithm, weights and grid size. Acquisition time alone does not create a new version. A dataset-scoped transaction lock deduplicates computation and commits the complete snapshot. The write path bounds the graph to 30,000 directed edges, grid to 5,000 candidates and storage to 64 snapshots per graph. Existing snapshots are never overwritten by a newer forecast. Downgrade only with empty Phase 5 tables or on a disposable target.

## Guest HTTP API

All routes are GET under `/api/v1/environment` and share the existing environmental rate limiter.

| Route | Input and output |
| --- | --- |
| `/layers` | Optional study slug. Layer units, methodology, fixed score legend, limitations and current availability. |
| `/heatmap` | Study slug, viewport, layer (`temperature`, `heat_index`, `ehes`, `availability`), optional snapshot ID or exact offset-aware `at`, optional grid size, limit and cell cursor. Returns GeoJSON. |
| `/pollution-map` | Same viewport and selection. Choose PM2.5, PM10, supported gases, dust, US AQI or European AQI. Returns GeoJSON with shared source metadata. |
| `/road-exposure` | Study slug, viewport, snapshot selector, limit and UUID cursor. Returns directed edge GeoJSON with background and components. |
| `/road-exposure/{edge_id}` | Directed UUID, study slug and selector. Returns the edge, geographic context and full snapshot provenance. |
| `/risk-snapshots` | Study slug, limit, optional offset-aware `before`. Lists versions. |
| `/risk-snapshots/{snapshot_id}` | Immutable fingerprint. Returns full manifest and freshness. |

Viewport inputs use `west`, `south`, `east`, and `north`. The default maximum response is 100 features. With no selector the map uses the latest current or forecast snapshot at or before now on the active graph. Use an explicit fingerprint to inspect a future or historical snapshot or to hold a stable version across paginated requests. Empty pages within coverage are valid. Outside coverage or without a matching snapshot returns 404. Status metadata distinguishes a historical snapshot from a stale live one. Public requests do not acquire environmental data or generate a snapshot.

## Research workflow

From the repository root in Windows PowerShell:

```powershell
$python = '.\venv\Scripts\python.exe'
& $python -m alembic upgrade head
& $python -m scripts.generate_risk_snapshot --study-area connaught-place --mode current --dry-run
& $python -m scripts.generate_risk_snapshot --study-area connaught-place --mode current --grid-size 100 --persist
$next = [DateTime]::UtcNow.Date.AddHours([DateTime]::UtcNow.Hour + 1)
& $python -m scripts.generate_risk_snapshot --mode forecast --at ($next.ToString("yyyy-MM-ddTHH:mm:ssZ")) --persist
& $python -m scripts.generate_risk_snapshot --mode historical --at 2025-06-01T09:00:00Z --request-budget 1 --persist
& $python -m scripts.export_risk_dataset <snapshot-fingerprint>
```

The generation CLI accepts a graph fingerprint, grid size, three weights that sum to one, a one- or two-call request budget, and an output directory. The defaults are two live provider calls or one historical call as needed, with no retries in the generation process. Dry-run makes no upstream or database calls. Repeating identical inputs reuses the persisted result. The export CLI reuses an existing snapshot without upstream calls. Exports contain road CSV, road and grid GeoJSON, a versioned manifest, and a sensitivity report. Use `data/raw/` or another appropriate ignored study directory.

Sensitivity compares the configured baseline with thermal-dominant (0.80, 0.10, 0.10), solar-dominant (0.25, 0.60, 0.15), and geography-enhanced (0.45, 0.15, 0.40) alternatives. It summarizes valid physical-geometric scores and tied-rank changes. All edges share thermal and solar inputs, so changing positive weights can change score distributions without changing rankings. This does not validate health outcomes.

The future routing interface reads bounded directed-edge inputs by study, graph, and risk snapshot, with an optional exact timestamp. Later routing will need to apply actual traversal durations and explicit unit normalization. Future ML can use provider temperature, humidity, radiation and wind, time and season, mapped greenery, trees, land use and roads, and separate station observations where available. Reproducing EHES would only approximate the baseline. Independent measurements and time-aware geographic validation are needed to establish local thermal or pollution accuracy.

## Verification commands

```powershell
& $python -m pytest -q
$env:ECONAV_LIVE_DB_TESTS = '1'
$env:ECONAV_LIVE_ENV_TESTS = '1'
$env:ECONAV_LIVE_GEO_TESTS = '1'
# Enable after creating the Connaught Place historical and two forecast snapshots.
$env:ECONAV_LIVE_RISK_TESTS = '1'
& $python -m pytest -q
```

Retain OpenStreetMap attribution, CAMS and Open-Meteo credit, and the underlying dataset licenses on exports and map displays. [OpenStreetMap licensing](https://www.openstreetmap.org/copyright), [Open-Meteo licensing](https://open-meteo.com/en/licence)
