# Phase 7 GeoAI research guide

Phase 7 asks whether archived forecast inputs can improve predictions at independent monitoring locations, and whether calibrated intervals retain coverage on later dates and held-out sites. Connaught Place remains the navigation demonstration area. Research collections may include additional Delhi NCR stations without importing their pedestrian graphs.

## Data and current evidence

| Input | Actual verification | Role and terms |
| --- | --- | --- |
| OpenAQ public archive, New Delhi location 8118, sensor 23534 | 48 hourly PM2.5 observations from 1–2 January 2026 India time. One location, zero duplicate or rejected rows in the pilot, and all 48 joined. The first and last timestamps are 31 December 19:30 UTC and 2 January 18:30 UTC. | Independent station labels in µg/m³. OpenAQ and original source terms apply. The daily archive rows omit original license and detailed QC metadata, so confirm attribution and redistribution terms before publishing raw observations. |
| Open-Meteo ECMWF IFS HRES single runs | Three archived runs initialized at 00 UTC on 30 December, 31 December and 1 January. Each exposed 168 hourly valid times on an approximately 9 km grid. Two initialization groups supplied the joined dataset. | Forecast predictors. Preserve Open-Meteo and ECMWF attribution. Initialization identifies the run; the archive response supplies no independently verified publication time. |
| Open-Meteo ERA5 | 48 new regional hourly timestamps on 1–2 January 2026, approximately 25 km. The development database also held 24 hourly values for 1 June 2025. | Reanalysis reference. Attribute Open-Meteo and Copernicus C3S/ECMWF and follow the cited source terms. |
| Copernicus Sentinel-2 L2A via Element 84 | Scene `S2B_43RGM_20250113_0_L2A` over a bounded Connaught Place window. 11,530 of 18,090 processing pixels valid after masking. The red/NIR bands and processing grid are 10 m, and the native scene classification mask is 20 m. | Vegetation context under the Copernicus Sentinel Data legal notice. Pixel counts describe this clip. Each scene is a related acquisition group. |
| OpenStreetMap mapped context | The versioned Connaught Place dataset fully covered the 100 m pilot station buffer. It returned zero mapped trees and zero mapped greenery fraction in that buffer. Both values describe the available map snapshot, whose retrieval postdates the pilot forecasts. | Dated optional spatial predictors under ODbL. Outside a fully covered buffer, values remain missing. |

The database also contained four risk snapshots, 6,236 directed pedestrian edges, and 24,944 exposure records. Model grids, repeated snapshots, road directions and EHES cannot supply independent targets. The OpenAQ v3 history path requires a configured API key. Public bulk collection works without one. This run found independent PM2.5 measurements only. Air temperature correction needs independent two-metre station measurements, PM10 needs independent monitor history, and land surface temperature needs quality-screened thermal scene labels across spatial and acquisition groups. Landsat scaling and masking were tested locally. Genuine Landsat thermal and Dynamic World acquisitions remain unverified.

## Reproduce the pilot

Run from the repository root in the existing Python 3.12 virtual environment. Install `requirements-dev.txt` for training and use `requirements-satellite.txt` for optional raster processing.

```powershell
python -m scripts.geoai_research audit
python -m scripts.geoai_research collect --station 8118 --start 2026-01-01 --end 2026-01-02 --with-forecast --with-reanalysis
python -m scripts.geoai_research build --input data/raw/phase7/sources.json --target pm25
python -m scripts.geoai_research train --dataset data/processed/phase7/dataset.json
python -m scripts.geoai_research satellite --start 2025-01-10 --end 2025-01-16 --pixels
python -m scripts.geoai_research context --dataset 4ccca2676cd67ea245fa7db780b1c63768abdb4824116730c7acf3e57c0b0075 --station openaq:8118 --lat 28.63576 --lon 77.22445
```

Use repeated `--input` records to combine station and date windows. Each acquisition allows up to seven dates. With a configured v3 key, add `--sensor` and choose one to five pages. Retain the original station, sensor, observation interval, source license and QC documentation in study records. For trusted local independent uploads, validate the same `Observation` schema in `app/ai/dataset.py` and include the source document and availability evidence. Use `build --publications evidence.json` only after verifying the issue log for each listed run. The JSON array takes one record per run with `model`, `initialized_at`, `published_at`, and the HTTPS `evidence` URL. The builder will reject joins where the documented publication is later than the observation. For Landsat experiments use Collection 2 Level-2 thermal DN and QA at matching cells. The helper converts the documented scaled Kelvin values to Celsius and masks fill, cloud, cirrus, shadow and snow. Thermal measurements require a separate target, acquisition timestamp, scene ID, native thermal resolution, processing resolution and provenance.

`audit` and `context` use read-only transactions on the guarded Neon development endpoint. The sample JSON preserves provenance and quality metadata. The CSV flattens sample IDs, timestamps, station coordinates, targets, and features for analysis. Keep both exports together. Output digests include provenance and retrieval timestamps, so a rebuild from frozen inputs is reproducible. Reacquisition records a new retrieval timestamp. Local data, model JSON, cards and per-sample evaluations are ignored by Git. Keep the model directory writable only by trusted operators.

## Experimental method

- Use station-time as the independent measurement key, or a raster-cell-time key for surface temperature. Filter incompatible units, flagged or implausible measurements, and conflicting duplicates. Keep timestamps in UTC and derive cyclic hour and annual season plus weekday in Asia/Kolkata. A half-hour match may interpolate forecast predictors between adjacent hourly values from one issued run while retaining the actual observation timestamp.
- Track issued run, lead time, source grid, target attribution, and feature availability. The current archived predictor path uses initialization as the alignment cutoff and marks availability unverified. Promotion requires independent publication-time evidence. Time-stamped spatial features can join only when available by the cutoff. OSM map retrieval, Sentinel acquisition and publication, and thermal acquisition have distinct meanings.
- Default screening requires 500 unique samples, five locations and coordinates, 60 UTC dates, three months, 80% completeness per weather field, at least 30 rows per split and ten calibration runs. Treat these as minimum experiment gates. Audit spatial and weather diversity for the intended use separately. The January pilot has one station, two contributing forecast runs and insufficient coverage. Its 48 rows fall on three UTC dates spanning two calendar months because of UTC conversion.
- Hold back locations using a seeded draw, reserve the latest dates for temporal tests, and separate training, validation and calibration earlier in time. Purge shared forecast and scene groups to isolate splits. Fit median imputation on training data. Choose among Ridge and a bounded Random Forest on validation MAE. Record the seed, features, models, gates and hyperparameters with the run. Compare against the strongest eligible validation baseline from training mean, local-hour climatology and, for temperature correction, the raw forecast on identical samples.
- Use split conformal prediction with maximum absolute residual per calibration forecast block and the finite-sample adjusted quantile. Report empirical coverage, interval width, MAE, RMSE, bias, median absolute error and R² where defined. Retain separate spatial and temporal reports with site, lead, month and relative target bands. Exchangeability across calibration and evaluation blocks is a modeling assumption. Dependence and distribution shift can degrade coverage.
- At 10%, 30% and 50% seeded simulated feature missingness, report errors and interval coverage with training medians. Use held-out spatial permutation MAE change for descriptive feature importance. Online inference abstains when required features are missing or outside training ranges. The pilot produced no genuine error, interval, feature-importance or missingness experiment estimates.
- Promotion is explicit. It requires improvement over the selected validation baseline on both untouched tests, empirical coverage within five percentage points below nominal or better, at least two held-out stations and ten forecast blocks per holdout, publication-time evidence, default gates, and the supported online feature contract. These are engineering criteria. The inference domain is limited to evaluated months and within 75 metres of held-out stations, subject to feature-range checks. Station-scale evaluation does not establish road-level accuracy.

Use `train --help` for model, feature, seed, calibration, and output options. Successful evaluation exports numeric model parameters, predictions and a model card with split IDs, candidate and baseline metrics, calibration, runtime, software versions, blockers, and a SHA-256 artifact checksum. `registry MODEL_ID approved` is restricted to eligible evaluated cards. Rejected and retired states are supported. Use only trusted local manifests and artifacts.

## Serving predictions

The guest endpoints share the environmental rate limiter. `GET /api/v1/ai/status`, `/api/v1/ai/models`, and `/api/v1/ai/models/{model_id}` expose availability and public metadata. `POST /api/v1/environment/predict` accepts `location`, `parameter`, `valid_at`, optional `initialized_at`, optional `model_id`, and `include_baseline`. The batch path `/api/v1/environment/predict/batch` accepts up to ten `locations` with shared prediction options.

The response separates eligibility, prediction, baseline, valid time and provenance. An approved prediction includes physical units and calibrated interval metadata. Without an eligible model, opting in to a fallback can return a regional provider value; for heat index it can return the existing deterministic NOAA-derived value. Model uncertainty remains unavailable in that case. There are zero approved entries from this run. Phase 6 routing continues to use its static environmental snapshots.

## Primary sources

- [OpenAQ public archive](https://docs.openaq.org/aws/about), [archive quick start and sample station](https://docs.openaq.org/aws/quick-start), and [OpenAQ terms and attribution](https://docs.openaq.org/about/terms).
- [Open-Meteo single runs](https://open-meteo.com/en/docs/single-runs-api) and [historical weather](https://open-meteo.com/en/docs/historical-weather-api).
- [Element 84 Earth Search](https://element84.com/geospatial/introducing-earth-search-v1-new-datasets-now-available/), [Sentinel-2 L2A collection](https://github.com/Element84/earth-search/blob/main/docs/collections/sentinel-2-l2a.md), and [USGS Landsat Collection 2 surface temperature](https://www.usgs.gov/landsat-missions/landsat-collection-2-surface-temperature).
- [OpenStreetMap copyright and ODbL terms](https://www.openstreetmap.org/copyright).
- [Angelopoulos and Bates, Conformal Prediction: A Gentle Introduction](https://www.jmlr.org/papers/volume25/23-1553/23-1553.pdf).

The [Phase 7B data-expansion guide](geoai_phase7b.md) documents the bounded OpenAQ and NOAA collections, fixed-lead experiment design, and registry decision rules.
