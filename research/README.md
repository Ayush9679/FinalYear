# Environmental research data

The [environmental data guide](../docs/environmental_data.md) documents the bounded collection CLI and reproducibility metadata. Keep data outputs under ignored `data/raw/` or a separate study directory. Record the CLI arguments, manifest, Git revision, study sampling design, and provider license for each dataset. Keep reanalysis, model forecasts, and instrument observations identifiable in every exported dataset.

Use archived single runs with known initialization for forecast skill analysis. Preserve observation period boundaries and quality flags. Evaluate station coverage and the consequences of missing data before using station readings as labels. Record source resolution and avoid treating neighbouring API queries as independent street-level observations.

The [geospatial guide](../docs/geospatial.md) covers versioned OSM graph and feature exports. Keep the ODbL attribution, graph fingerprint and algorithm configuration with any analysis. Document the Phase 3 model grid and valid-time joins when associating environmental variables with edges.

The [heat-exposure methodology](methodology/heat_exposure_baseline.md) describes snapshot pairing, sensitivity and independent validation.

The [Phase 7 GeoAI research guide](../docs/geoai.md) covers dataset readiness, reproducible experiments, calibration, and model eligibility.

The [Phase 7B data-expansion guide](../docs/geoai_phase7b.md) records the operational collection and station-level evaluation workflow.
