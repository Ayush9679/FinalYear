# EcoNav AI Phase 10 research report

Updated 2026-11-26. This report consolidates retained artifacts and bounded new analyses; exploratory reused holdouts are explicitly not independent confirmation.

## Executive summary

Phase 10 completed a read-only diagnostic pass over the retained Phase 7B PM2.5, PM10 and air-temperature datasets; generated paired routing summaries from the existing Phase 8 benchmark; and reconciled Phase 9 simulated navigation evidence. No model was approved. The Phase 8 paired benchmark yielded no route changes and zero measured paired differences. The temperature provider baseline remained stronger than exploratory ML on the spatial holdout. Environmental predictions remain retrospective or assumption-based because the fixed-lead archive does not establish publication-time availability. No independent street-level thermal validation or real mobile GPS field data are present.

## Research questions and evidence limits

The available artifacts support reproducibility, software behavior, temporal-routing feasibility, and negative comparative results. They do not support claims of validated street-scale prediction, calibrated uncertainty-aware optimization, or real-world pedestrian exposure reduction.

## Data and GeoAI diagnostics

See `results/tables/evidence_inventory.csv`, `results/tables/dataset_inventory.csv` and `results/tables/geoai_exploratory_metrics.csv`. PM2.5 contains 69,628 aligned records across 18 locations and 218 days; PM10 contains 65,667 across 17 locations and 208 days; air temperature contains 11,873 across 12 stations and 133 days. PM archives span late December 2025 through August 2026; temperature starts April 2026. Inputs combine archived forecasts with observations; 24-hour issuance is an assumption, not a verified publication timestamp. These reused Phase 7B evaluation partitions are exploratory. The inventory records source, period, spatial/temporal support, license caveats and forecast eligibility for observations, reanalysis, Sentinel-2 and OSM.

The bounded refinement used Ridge and a deliberately small HistGradientBoosting fit with training-only median imputation, evaluated on the existing temporal and station holdouts. It is not a fresh independent evaluation. PM exploratory MAEs were very large and biases positive. For temperature, raw provider MAE/RMSE were 1.97/2.35 C on the temporal partition and 1.63/2.09 C on spatial; HistGradientBoosting was 1.76/2.15 C temporal but 2.50/3.09 C spatial. Ridge was worse than raw provider on both. Interval coverage was not recalibrated in this rerun; existing rejected cards remain authoritative for interval gates and approval blockers.

Safe lag feasibility was computed with the conservative rule observation timestamp <= feature_available_at. Missing history counts are in the JSON diagnostic. These lag features were not fed to models because operational history availability and split-safe feature construction are not established. No feature leakage claim is made beyond the enforced cutoff and existing partition boundaries.

## PURA comparative results and statistics

`experiments/routing/paired_routing_summary.json` and `paired_routing_results.csv` analyze the existing Phase 8 static-at-departure versus temporal comparison. There were 30 attempted OD pairs and 222 matched route comparisons across heat (72), balanced (72), and pollution (78); 12 comparisons were unavailable. All 222 matched selected paths were identical. Every reported paired difference for distance, duration, heat, PM2.5 and PM10 was zero where measurable. Cluster bootstrap intervals over OD pairs were degenerate [0,0], reflecting identity and no observed variance; this is descriptive, not evidence of equivalence or superiority. Repeated departures remain clustered by OD pair. Heat coverage is incomplete in 12 pollution-strategy records and is retained as missing.

The benchmark is a historical, small candidate set and reused Phase 8 holdout. It does not establish a benefit of temporal routing. A separate deterministic synthetic graph counterexample is recorded at `experiments/ablation/synthetic_route_choice.json`: under deliberately geography-dominant synthetic weights PURA selected green edges 4/5 (295.6 m, heat exposure 71.86); when geography was ablated it selected shortest edges 1/3 (195.6 m, heat exposure 240.73). PM2.5 exposure rose from 81.49 to 123.17 on the green detour, illustrating objective trade-offs. This is mechanism verification on a fixture, not empirical evidence.

## Navigation evaluation

Phase 9 recorded 8/8 simulated replay scenarios passing on a genuine pedestrian graph. Verification summary: `True` simulated GPS on genuine graph. This is engineering verification, not mobile field accuracy. Scenario metrics show one confirmed connected-network deviation, one manual reroute, and unchanged forecast refresh retained the route. Exposure coverage varied by scenario; stationary pause coverage was 44.4%, long-gap recovery 0%, and one normal case 100%. See Phase 9 source CSVs and `results/tables/navigation_performance.csv`.

Performance numbers are small-sample local measurements: graph load mean 1,880 ms (n=1); candidate retrieval 73.6 ms (n=23); constrained matching 0.074 ms (n=30); graph-wide matching 553.8 ms (n=3); exposure accounting 0.78 ms (n=30); forecast cache miss 265.7 ms (n=14), hit 0.025 ms (n=28); automatic reroute service 1,109 ms (n=1). These do not establish production-scale latency.

## Ablation, sensitivity, and visualization status

The Phase 8 benchmark varies route objective (heat, pollution, balanced) and departure times, but produced identical paths across static and temporal search. Bounded synthetic one-factor sweeps are in `experiments/sensitivity/phase10_sensitivity.json` and `results/tables/sensitivity_*.csv`. They characterize only fixture behavior. The actual-data identity SVG is `experiments/routing/phase8_paired_results.svg`; it reports no route differences.

## Literature, novelty, and defensible contribution

The focused review (25 references, DOI/authoritative links) covers thermal route choice, air-pollution exposure routing, time-dependent routing, spatial/temporal validation, uncertainty, heat metrics and map-matching context. Prior work already establishes heat-sensitive pedestrian route choice, pollution-aware routing, and time-dependent shortest-path methods. Combining these components alone is not algorithmic novelty. The strongest supported contribution is an engineering and methodological integration: frozen environmental timelines, conservative missing-value eligibility, exposure accounting through route revisions, no-wait temporal multi-label search, and reproducible simulated replay on a real pedestrian graph. Empirical environmental efficacy and calibrated uncertainty optimization remain unvalidated.

Recommended title: **Forecast-Aware Multi-Objective Pedestrian Routing with Exposure Accounting: A Reproducible Engineering Evaluation in a Data-Sparse Urban Context**. Preserve PURA as the system’s algorithm name, while avoiding 'predictive uncertainty-aware' as an empirical claim until calibrated uncertainty is evaluated.

## Reproducibility and limitations

Reproduce retained diagnostics with `python -m scripts.geoai_diagnostics --dataset data/processed/phase7b/pollution-regional/pm25/samples.jsonl.gz --dataset data/processed/phase7b/pollution-regional/pm10/samples.jsonl.gz --dataset data/processed/phase7b/thermal-regional/air_temperature/samples.jsonl.gz --output data/processed/phase10/geoai_diagnostics.json --seed 42`. Rebuild routing statistics with `python -m scripts.phase10_benchmark_analysis --input data/raw/routing-phase8/comparable-benchmark/results.json --output research/experiments/routing --seed 42 --bootstrap 2000`. Rebuild summary tables using `python -m scripts.phase10_research_outputs`.

Database state, production configuration, and migrations were not modified. Existing model cards remain rejected; one PM10 RF artifact has no card.json, so its experiment record and model file are reported without fabricating a card. Key limitations: sparse station coverage, observation and forecast provenance constraints, short seasonal coverage, reused holdouts, no verified issuance timestamps, no pedestrian microclimate measurements, no independent route-choice outcomes, small route-pair set, and simulated rather than field GPS.

### Bounded synthetic sensitivity outcomes

All rows below are deterministic mechanism experiments on one synthetic graph (one OD pair), not genuine Connaught Place sensitivity evidence. Runtime is a local single-run measurement and is not used for statistical inference.

- Detour budgets 0%, 10%, 25% and 50% all selected the 195.57 m shortest path. The greener path is 51.2% longer, just outside the 50% cap; the independent control confirms the alternative becomes eligible at 52%. This is a fixture threshold check, not the requested genuine-OD detour sensitivity.
- Walking speeds 3/4/5 km/h selected the 295.60 m green route in all cases. Durations were 354.72s, 266.04s, 212.83s; EHES-min were 27.55, 31.38, 29.64; PM2.5 concentration-time were 77.05, 66.43, 64.63. Faster speed reduced PM dose in this fixture, while heat exposure was non-monotone due to the changing timeline.
- Forecast time-step settings 30/60/120s selected the same edges [4, 5] and yielded 31.52 EHES-min in this fixture; this is a label-bucket stability check only.
- Objective preferences selected routes: time_dominant=[1, 3]; heat_dominant=[4, 5]; pollution_dominant=[1, 3]; balanced=[1, 3]; mixed_environmental=[1, 3]. Heat-dominant selected the greener detour; time-, pollution-, balanced- and mixed-weight objectives selected the shorter path under this context.
- EHES weight variants and selected routes: baseline=[4, 5] (EHES-min 31.52); thermal_emphasis=[4, 5] (EHES-min 28.89); solar_emphasis=[4, 5] (EHES-min 41.03); geography_emphasis=[4, 5] (EHES-min 21.53); geography_excluded=[1, 3] (EHES-min 37.23); solar_excluded=[4, 5] (EHES-min 23.27). Geography-excluded selected the short route; other tested weights selected the green route. This tests sensitivity of the existing weighted index, not physiological validity.
- Synthetic adaptation used an 8% score improvement and 10% extra walking time. The 3x3 (minimum improvement 2/5/10%; time cap 5/15/25%) grid rejected all 5% time-cap cases, accepted 2% and 5% thresholds at 15/25% caps, and rejected 10% improvement thresholds as insufficient. Separate controls returned identical-route, missing-coverage, excessive-time and insignificant-improvement statuses as expected. Production defaults were unchanged.

### Controlled temporal counterexample and controls

On the changing synthetic heat timeline, the departure-only selection was edges [1, 3] and temporal PURA selected [4, 5]. Both selected paths were then evaluated with the same frozen temporal evaluator. Static-selected route: 72.26 EHES-min / 56.19 PM2.5 concentration-time; temporal-selected route: 31.52 EHES-min / 63.29 PM2.5 concentration-time. The temporal path incurred a 51.2% detour and lowered heat exposure while raising PM2.5 dose. Fixed expected exposures and route identities are asserted in `tests/test_phase10_sensitivity.py`. Constant-condition equivalence, a second departure period, horizon exhaustion and detour-budget controls are also recorded. Synthetic only; no field benefit claim.
