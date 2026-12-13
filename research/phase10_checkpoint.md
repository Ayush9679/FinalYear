# Phase 10 checkpoint

Updated 2026-11-26. Phase 9 remains preserved. Synthetic sensitivity and temporal controls are now completed; genuine OD sensitivity replay and independent environmental validation remain outside retained evidence.

## Completed

- Read the Phase 10 request and reconciled Phase 7B, Phase 8, rejected model folders, and final Phase 9 artifacts.
- Completed retained Phase 7C diagnostic run for PM2.5, PM10 and air temperature. Results: 69,628 / 65,667 / 11,873 rows; 18 / 17 / 12 stations; 218 / 208 / 133 covered days. Fixed-lead publication time remains assumed/unverified. Indexed lag-window calculation now avoids repeated full-history scans while preserving the cutoff rule.
- Ran bounded exploratory Ridge and HistGradientBoosting comparisons on reused Phase 7B splits. No new independent evaluation or model approval. Full metrics and existing rejected-card metrics are in `results/tables/geoai_exploratory_metrics.csv` and `results/tables/model_card_metrics.csv`.
- Reanalyzed the Phase 8 paired benchmark with OD-cluster bootstrap (seed 42, 2,000 replicates): 222 matched pairs, all 222 route identities equal, zero paired differences, degenerate [0,0] intervals. Twelve rows unavailable. This is historical/exploratory, not an equivalence test.
- Added and passed a bounded synthetic PURA green-route counterexample and geography ablation test. Full synthetic objective selected edges 4/5 (295.60 m, EHES 71.86); geography-ablated objective selected edges 1/3 (195.57 m, EHES 240.73). PM2.5 exposure changed in the opposing direction. Results at `experiments/ablation/synthetic_route_choice.json`.
- Reused Phase 9 final evidence: 8/8 simulated replay scenarios passed on genuine 2,804-node / 6,236-directed-edge network. No mobile field GPS accuracy claim.
- Added targeted narrative literature review, 25-row comparison matrix, BibTeX, model/data/navigation tables, route benchmark SVG, research report, limitations and reproducibility notes.
- Added six-row source inventory with retained provenance, time/spatial support, license caveats and forecast-availability classifications.
- Added bounded deterministic sensitivity sweep: four detour caps, three walking speeds, three time-label steps, five route objective mixes, six EHES weight configurations, 3x3 adaptation thresholds, changing/constant environmental timelines, departure variation, forecast horizon exhaustion and detour feasibility. Outputs are machine-readable JSON/CSV plus vector SVG figures.
- Controlled temporal case: departure-only selection edges 1/3; temporal PURA edges 4/5. Under a common frozen temporal evaluator, heat exposure was 72.26 vs 31.52 EHES-min and PM2.5 concentration-time was 56.19 vs 63.29. Added direct midpoint accumulator test against fixed expected results. Step-size sensitivity at 30/60/120 seconds retained the same route and exposure on the fixture.
- Verified literature matrix now has complete author names for all 25 entries; bibliography regenerated from the verified matrix.
- Focused tests passed: 17 passed. Final full suite: 175 passed / 21 skipped in 24.78s.
- Final Ruff lint and formatting checks passed. Dependency compatibility passed; Alembic head is `0004_risk`; `git diff --check` passed. Credential-pattern scan found no matches in Phase 10-authored source/report files.

## Reproduction commands

```powershell
.\venv\Scripts\python.exe -m scripts.geoai_diagnostics --dataset data/processed/phase7b/pollution-regional/pm25/samples.jsonl.gz --dataset data/processed/phase7b/pollution-regional/pm10/samples.jsonl.gz --dataset data/processed/phase7b/thermal-regional/air_temperature/samples.jsonl.gz --output data/processed/phase10/geoai_diagnostics.json --seed 42
.\venv\Scripts\python.exe -m scripts.phase10_benchmark_analysis --input data/raw/routing-phase8/comparable-benchmark/results.json --output research/experiments/routing --seed 42 --bootstrap 2000
.\venv\Scripts\python.exe -m scripts.phase10_research_outputs
.\venv\Scripts\python.exe -m scripts.phase10_sensitivity
.\venv\Scripts\python.exe -m pytest tests/test_research_evaluation.py tests/test_geoai_diagnostics.py tests/test_pura.py tests/test_pura_research.py -q
```

## Remaining

- Genuine OD-pair detour/speed/weight sensitivity over frozen environmental bundles remains unavailable; retained Phase 8 outputs do not contain a bundle capable of recomputing those alternatives. The new sensitivity outcomes are synthetic mechanism checks.
- GPS matching threshold sweeps are not included; Phase 9 provides only bounded scenario outcomes and local timings.
- PNG figure exports were not generated because the environment lacks a raster renderer; vector SVGs were created.
- Some source license terms remain provider-specific or unspecified in raw OpenAQ provenance; verify before redistribution.
- Independent validation is not possible from current evidence: forecast publication times are not verified; no street-level thermal field dataset or mobile GPS ground truth exists. Preserve rejected model states and production settings.

## Boundaries

No production database, `.env`, migration, or model eligibility state was changed. No new data was acquired. PM10 RF model folder `18538d27df6f392bf6551e78c1f360a8b2de4b2e2271a3a7c2aa61e8e95750bd` has no `card.json`; do not reconstruct a missing card from assumptions. Phase 10 remains partial until all feasible requested checks are done and these limitations are reported.
