# Phase 7B genuine data expansion

## Scope and outcome

Phase 7B expands the Phase 7 research workflow with genuine station observations. It provides bounded, restartable anonymous collection from the OpenAQ public archive, independent NOAA GHCNh station-temperature collection, fixed-lead weather predictors, reproducible compressed exports, quality reports, and local model experiments.

The pollution and temperature experiments remain station-level. They do not validate conditions on pedestrian road segments or pedestrian thermal exposure.

## Sources and provenance

OpenAQ location IDs in `research/delhi_monitoring_sites.json` were checked through the public OpenAQ Explorer before collection. The archive records preserve the location ID, sensor ID, source timestamp, coordinates, original archive URL, file SHA-256 and attribution. OpenAQ terms require review of original provider terms and source attribution.

NOAA GHCNh station discovery uses the authoritative NCEI station list and retrieves bounded station-year PSV files. Only unflagged, finite Celsius temperature readings at verified station coordinates enter the temperature experiment. The extraction report retains missing and flagged record counts. GHCNh measurements are regional station observations.

Fixed-lead weather features come from Open-Meteo Previous Runs with ECMWF IFS selected. `_previous_day2` represents a nominal 48-hour prior forecast for each valid time. The source gives a fixed lead-time series, not the exact initialization and publication timestamp for every value. Each sample therefore uses a conservative 24-hour prediction cutoff, records this availability assumption, and remains ineligible for the online model registry. Open-Meteo attribution is required.

## Commands

Use staged bounded collection. Each command writes a completed-file receipt with retrieval time and SHA-256, and resumes from verified receipts.

~~~powershell
python -m scripts.geoai_expansion archive --start 2026-01-01 --end 2026-08-31 --files 5000 --requests 6000 --mib 80 --seconds 1200
python -m scripts.geoai_expansion noaa-index
python -m scripts.geoai_expansion noaa --start 2026-01-01 --end 2026-08-31 --mib 120
python -m scripts.geoai_expansion prepare --name pollution-regional --start 2026-01-01 --end 2026-08-31 --targets pm25 pm10 --files 120 --mib 100 --seconds 900
python -m scripts.geoai_expansion prepare --name thermal-regional --start 2026-01-01 --end 2026-08-31 --targets air_temperature --files 150 --mib 80 --seconds 900
python -m scripts.geoai_expansion fit --name pollution-regional --target pm25
python -m scripts.geoai_expansion fit --name pollution-regional --target pm10
python -m scripts.geoai_expansion fit --name thermal-regional --target air_temperature
~~~

Use `--dry-run` before a collection. Set explicit file, request, storage and deadline budgets for larger studies. A confirmed 404 is retained as a missing receipt. Re-run with `--retry-missing` only when the upstream archive may have changed.

## Experiment design

The OpenAQ archive is sampled on exact local clock hours. Sub-hourly reports are not replicated or interpolated into labels. Equivalent records are deduplicated, conflicting sensor values are excluded, and each retained record is one station-time observation. Weather values are joined on the preceding UTC hour without target interpolation.

The splits are chronological training, validation, calibration, temporal test and later-period held-out station test. Forecast groups are purged across split boundaries. Feature medians are fit solely on training values. The evaluated candidates are Ridge and a bounded Random Forest. Baselines include training mean, local-hour climatology, station climatology and, for temperature, the untouched Open-Meteo weather forecast plus training-period bias correction.

Intervals use split conformal maximum absolute residuals per UTC-day proxy group. This grouping is an operational approximation because Previous Runs exposes a fixed-lead series without exact issued-run identifiers. Reported coverage therefore has no unconditional guarantee under spatial or temporal dependence.

The model experiment stores compressed JSONL and CSV inputs, station inventory, data-quality output, split manifest, test predictions, fixed-seed missing-data masks, model card, artifact checksum, feature importance, and outcomes. The registry can only approve a model after independent held-out results exceed the relevant baseline, calibration meets the documented gate, and online feature and publication evidence are present.

## Current limitations

The OpenAQ archive may omit days, detailed quality fields or location license information. The implementation reports those observations and does not infer missing data. CAMS archived forecasts were investigated but require Atmosphere Data Store registration and are not injected as historical labels or baselines. Sentinel-2 and OSM features remain absent from primary historical experiments because their observed or retrieval dates do not establish that they were available at each cutoff.

The experimental fixed-lead predictor setup produces useful offline forecast-correction evidence. It is excluded from online API model activation. API endpoints keep returning an explicit model-unavailable state plus an optional regional baseline until a separate operationally reproducible model satisfies the approval criteria.

## Phase 7C diagnostics

Phase 7C preserves the six Phase 7B cards and generates a separate, read-only
diagnostic report. It audits the recorded metrics, target distributions,
missingness, station/month/hour strata, forecast-availability evidence and
safe station-history feasibility. Its bounded Ridge and histogram-gradient
boosting comparison is explicitly exploratory when it reuses the Phase 7B
holdout; it cannot qualify a registry artifact. In particular, a Previous Runs
fixed-lead value has an assumed cutoff, not verified online publication time.

Run it against the retained datasets, for example:

~~~powershell
python -m scripts.geoai_diagnostics --dataset data/processed/phase7b/pollution-regional/pm25/samples.jsonl.gz --dataset data/processed/phase7b/pollution-regional/pm10/samples.jsonl.gz --dataset data/processed/phase7b/thermal-regional/air_temperature/samples.jsonl.gz
~~~

For Phase 8, routing may continue to consume provider forecasts, deterministic
heat index and experimental EHES with their existing provenance. Station-model
outputs remain research-only until a fresh independent evaluation has verified
predictor availability and a domain-appropriate model is approved.

## References

- [OpenAQ Open Data on AWS](https://docs.openaq.org/aws/about) and [OpenAQ terms](https://docs.openaq.org/about/terms)
- [NOAA GHCNh](https://www.ncei.noaa.gov/products/global-historical-climatology-network-hourly)
- [Open-Meteo Previous Runs API](https://open-meteo.com/en/docs/previous-runs-api)
- [Open-Meteo terms](https://open-meteo.com/en/terms)
- [CAMS archived forecast availability](https://confluence.ecmwf.int/pages/viewpage.action?pageId=540559413)
