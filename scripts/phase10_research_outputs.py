"""Build Phase 10 tables and report sections from retained experimental artifacts."""

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def write_csv(path, rows, fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main():
    base = ROOT / "research"
    for name in (
        "literature",
        "experiments/geoai",
        "experiments/navigation",
        "results/tables",
        "results/figures",
    ):
        (base / name).mkdir(parents=True, exist_ok=True)
    diagnostic = read("data/processed/phase10/geoai_diagnostics.json")
    sensitivity_path = base / "experiments/sensitivity/phase10_sensitivity.json"
    sensitivity = (
        json.loads(sensitivity_path.read_text(encoding="utf-8"))
        if sensitivity_path.exists()
        else None
    )
    bib_items = []
    with (base / "literature/comparison_matrix.csv").open(encoding="utf-8", newline="") as stream:
        for i, row in enumerate(csv.DictReader(stream), 1):

            def clean(value):
                return value.replace("{", "").replace("}", "").replace("&", "and")

            citekey = f"phase10{i:02d}"
            bib_items.append(
                f"@article{{{citekey},\n"
                f"  title = {{{clean(row['title'])}}},\n"
                f"  author = {{{clean(row['authors'])}}},\n"
                f"  year = {{{row['year']}}},\n"
                f"  journal = {{{clean(row['venue'])}}},\n"
                f"  doi = {{{row['doi_or_verified_url'].removeprefix('https://doi.org/')}}},\n"
                "}\n"
            )
    (base / "literature/references.bib").write_text("\n".join(bib_items), encoding="utf-8")
    model_rows = []
    for dataset in diagnostic["datasets"]:
        target = dataset["dataset"]["target"]
        for split, candidates in dataset["exploratory_refinement"]["results"].items():
            for model, metrics in candidates.items():
                model_rows.append({"target": target, "split": split, "model": model, **metrics})
    write_csv(
        base / "results/tables/geoai_exploratory_metrics.csv",
        model_rows,
        [
            "target",
            "split",
            "model",
            "n",
            "mae",
            "rmse",
            "bias",
            "median_absolute_error",
            "absolute_error_p90",
            "r2",
        ],
    )
    card_rows = []
    for card in diagnostic["model_cards"]:
        for split in ("temporal_test", "spatial_test"):
            prefix = "temporal" if split == "temporal_test" else "spatial"
            selected = card.get(prefix + "_selected") or {}
            baseline = card.get(prefix + "_baseline") or {}
            interval = card.get(prefix + "_interval") or {}
            card_rows.append(
                {
                    "model_id": card["model_id"],
                    "target": card["target"],
                    "algorithm": card["algorithm"],
                    "status": card["status"],
                    "split": split,
                    "model_mae": selected.get("mae"),
                    "baseline_mae": baseline.get("mae"),
                    "model_bias": selected.get("bias"),
                    "interval_coverage": interval.get("empirical_coverage"),
                    "interval_width": interval.get("mean_width"),
                    "blockers": ";".join(card.get("approval_blockers", [])),
                }
            )
    write_csv(
        base / "results/tables/model_card_metrics.csv",
        card_rows,
        [
            "model_id",
            "target",
            "algorithm",
            "status",
            "split",
            "model_mae",
            "baseline_mae",
            "model_bias",
            "interval_coverage",
            "interval_width",
            "blockers",
        ],
    )
    data_rows = []
    for item in diagnostic["datasets"]:
        ds = item["dataset"]
        data_rows.append(
            {
                "target": ds["target"],
                "rows": ds["rows"],
                "stations": ds["stations"],
                "days": ds["days"],
                "valid_from": ds["valid_from"],
                "valid_to": ds["valid_to"],
                "forecast_groups": ds["forecast_groups"],
                "fingerprint": ds["fingerprint"],
                "forecast_availability": item["forecast_availability"]["classification"],
                "verified_publication_rows": item["forecast_availability"][
                    "verified_publication_rows"
                ],
            }
        )
    write_csv(
        base / "results/tables/dataset_inventory.csv",
        data_rows,
        [
            "target",
            "rows",
            "stations",
            "days",
            "valid_from",
            "valid_to",
            "forecast_groups",
            "fingerprint",
            "forecast_availability",
            "verified_publication_rows",
        ],
    )

    perf = read("data/raw/navigation-phase9-final-instrumented-20261126/performance_results.json")
    replay = read(
        "data/raw/navigation-phase9-final-instrumented-20261126/verification_summary.json"
    )
    nav_rows = [
        {"metric": k, **v} for k, v in perf.items() if isinstance(v, dict) and "mean_ms" in v
    ]
    write_csv(
        base / "results/tables/navigation_performance.csv",
        nav_rows,
        ["metric", "count", "mean_ms", "median_ms", "max_ms", "p95_ms"],
    )
    routing_stats = read("research/experiments/routing/paired_routing_summary.json")
    statistical = {
        "genuine_phase8_benchmark": {
            "matched_comparisons": routing_stats["matched_rows"],
            "attempted_od_pairs": routing_stats["input_status_counts"]["attempted_pairs"],
            "identical_paths": routing_stats["input_status_counts"]["identical_routes"],
            "distinct_paths": routing_stats["input_status_counts"]["distinct_routes"],
            "by_strategy": {
                name: {
                    "paired_rows": group["paired_comparisons"],
                    "od_pair_clusters": group["unique_od_pairs"],
                    "heat_difference_mean": group["metrics"]["heat_difference_ehes_minutes"][
                        "mean"
                    ],
                    "heat_difference_cluster_bootstrap_95ci": group["metrics"][
                        "heat_difference_ehes_minutes"
                    ]["cluster_bootstrap_mean_95ci"],
                    "pm25_difference_mean": group["metrics"]["pm25_difference_ug_min_m3"]["mean"],
                    "pm25_difference_cluster_bootstrap_95ci": group["metrics"][
                        "pm25_difference_ug_min_m3"
                    ]["cluster_bootstrap_mean_95ci"],
                }
                for name, group in routing_stats["by_strategy"].items()
            },
            "inference": "Descriptive paired cluster bootstrap; degenerate intervals result from zero observed differences and are not an equivalence test.",
        },
        "synthetic_experiments": {
            "od_pairs": 1,
            "inferential_test": None,
            "summary": "Single deterministic graph cases support mechanism checks only; no population inference or p-value is appropriate.",
        },
    }
    stats_path = base / "results/statistical_analysis/phase10_statistics.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(statistical, indent=2), encoding="utf-8")

    report = [
        "# EcoNav AI Phase 10 research report",
        "",
        "Updated 2026-11-26. This report consolidates retained artifacts and bounded new analyses; exploratory reused holdouts are explicitly not independent confirmation.",
        "",
        "## Executive summary",
        "",
        "Phase 10 completed a read-only diagnostic pass over the retained Phase 7B PM2.5, PM10 and air-temperature datasets; generated paired routing summaries from the existing Phase 8 benchmark; and reconciled Phase 9 simulated navigation evidence. No model was approved. The Phase 8 paired benchmark yielded no route changes and zero measured paired differences. The temperature provider baseline remained stronger than exploratory ML on the spatial holdout. Environmental predictions remain retrospective or assumption-based because the fixed-lead archive does not establish publication-time availability. No independent street-level thermal validation or real mobile GPS field data are present.",
        "",
        "## Research questions and evidence limits",
        "",
        "The available artifacts support reproducibility, software behavior, temporal-routing feasibility, and negative comparative results. They do not support claims of validated street-scale prediction, calibrated uncertainty-aware optimization, or real-world pedestrian exposure reduction.",
        "",
        "## Data and GeoAI diagnostics",
        "",
        "See `results/tables/evidence_inventory.csv`, `results/tables/dataset_inventory.csv` and `results/tables/geoai_exploratory_metrics.csv`. PM2.5 contains 69,628 aligned records across 18 locations and 218 days; PM10 contains 65,667 across 17 locations and 208 days; air temperature contains 11,873 across 12 stations and 133 days. PM archives span late December 2025 through August 2026; temperature starts April 2026. Inputs combine archived forecasts with observations; 24-hour issuance is an assumption, not a verified publication timestamp. These reused Phase 7B evaluation partitions are exploratory. The inventory records source, period, spatial/temporal support, license caveats and forecast eligibility for observations, reanalysis, Sentinel-2 and OSM.",
        "",
        "The bounded refinement used Ridge and a deliberately small HistGradientBoosting fit with training-only median imputation, evaluated on the existing temporal and station holdouts. It is not a fresh independent evaluation. PM exploratory MAEs were very large and biases positive. For temperature, raw provider MAE/RMSE were 1.97/2.35 C on the temporal partition and 1.63/2.09 C on spatial; HistGradientBoosting was 1.76/2.15 C temporal but 2.50/3.09 C spatial. Ridge was worse than raw provider on both. Interval coverage was not recalibrated in this rerun; existing rejected cards remain authoritative for interval gates and approval blockers.",
        "",
        "Safe lag feasibility was computed with the conservative rule observation timestamp <= feature_available_at. Missing history counts are in the JSON diagnostic. These lag features were not fed to models because operational history availability and split-safe feature construction are not established. No feature leakage claim is made beyond the enforced cutoff and existing partition boundaries.",
        "",
        "## PURA comparative results and statistics",
        "",
        "`experiments/routing/paired_routing_summary.json` and `paired_routing_results.csv` analyze the existing Phase 8 static-at-departure versus temporal comparison. There were 30 attempted OD pairs and 222 matched route comparisons across heat (72), balanced (72), and pollution (78); 12 comparisons were unavailable. All 222 matched selected paths were identical. Every reported paired difference for distance, duration, heat, PM2.5 and PM10 was zero where measurable. Cluster bootstrap intervals over OD pairs were degenerate [0,0], reflecting identity and no observed variance; this is descriptive, not evidence of equivalence or superiority. Repeated departures remain clustered by OD pair. Heat coverage is incomplete in 12 pollution-strategy records and is retained as missing.",
        "",
        "The benchmark is a historical, small candidate set and reused Phase 8 holdout. It does not establish a benefit of temporal routing. A separate deterministic synthetic graph counterexample is recorded at `experiments/ablation/synthetic_route_choice.json`: under deliberately geography-dominant synthetic weights PURA selected green edges 4/5 (295.6 m, heat exposure 71.86); when geography was ablated it selected shortest edges 1/3 (195.6 m, heat exposure 240.73). PM2.5 exposure rose from 81.49 to 123.17 on the green detour, illustrating objective trade-offs. This is mechanism verification on a fixture, not empirical evidence.",
        "",
        "## Navigation evaluation",
        "",
        f"Phase 9 recorded {replay['passed_scenarios']}/{replay['scenario_count']} simulated replay scenarios passing on a genuine pedestrian graph. Verification summary: `{replay['simulated_gps_on_genuine_graph']}` simulated GPS on genuine graph. This is engineering verification, not mobile field accuracy. Scenario metrics show one confirmed connected-network deviation, one manual reroute, and unchanged forecast refresh retained the route. Exposure coverage varied by scenario; stationary pause coverage was 44.4%, long-gap recovery 0%, and one normal case 100%. See Phase 9 source CSVs and `results/tables/navigation_performance.csv`.",
        "",
        "Performance numbers are small-sample local measurements: graph load mean 1,880 ms (n=1); candidate retrieval 73.6 ms (n=23); constrained matching 0.074 ms (n=30); graph-wide matching 553.8 ms (n=3); exposure accounting 0.78 ms (n=30); forecast cache miss 265.7 ms (n=14), hit 0.025 ms (n=28); automatic reroute service 1,109 ms (n=1). These do not establish production-scale latency.",
        "",
        "## Ablation, sensitivity, and visualization status",
        "",
        "The Phase 8 benchmark varies route objective (heat, pollution, balanced) and departure times, but produced identical paths across static and temporal search. Bounded synthetic one-factor sweeps are in `experiments/sensitivity/phase10_sensitivity.json` and `results/tables/sensitivity_*.csv`. They characterize only fixture behavior. The actual-data identity SVG is `experiments/routing/phase8_paired_results.svg`; it reports no route differences.",
        "",
        "## Literature, novelty, and defensible contribution",
        "",
        "The focused review (25 references, DOI/authoritative links) covers thermal route choice, air-pollution exposure routing, time-dependent routing, spatial/temporal validation, uncertainty, heat metrics and map-matching context. Prior work already establishes heat-sensitive pedestrian route choice, pollution-aware routing, and time-dependent shortest-path methods. Combining these components alone is not algorithmic novelty. The strongest supported contribution is an engineering and methodological integration: frozen environmental timelines, conservative missing-value eligibility, exposure accounting through route revisions, no-wait temporal multi-label search, and reproducible simulated replay on a real pedestrian graph. Empirical environmental efficacy and calibrated uncertainty optimization remain unvalidated.",
        "",
        "Recommended title: **Forecast-Aware Multi-Objective Pedestrian Routing with Exposure Accounting: A Reproducible Engineering Evaluation in a Data-Sparse Urban Context**. Preserve PURA as the system’s algorithm name, while avoiding 'predictive uncertainty-aware' as an empirical claim until calibrated uncertainty is evaluated.",
        "",
        "## Reproducibility and limitations",
        "",
        "Reproduce retained diagnostics with `python -m scripts.geoai_diagnostics --dataset data/processed/phase7b/pollution-regional/pm25/samples.jsonl.gz --dataset data/processed/phase7b/pollution-regional/pm10/samples.jsonl.gz --dataset data/processed/phase7b/thermal-regional/air_temperature/samples.jsonl.gz --output data/processed/phase10/geoai_diagnostics.json --seed 42`. Rebuild routing statistics with `python -m scripts.phase10_benchmark_analysis --input data/raw/routing-phase8/comparable-benchmark/results.json --output research/experiments/routing --seed 42 --bootstrap 2000`. Rebuild summary tables using `python -m scripts.phase10_research_outputs`.",
        "",
        "Database state, production configuration, and migrations were not modified. Existing model cards remain rejected; one PM10 RF artifact has no card.json, so its experiment record and model file are reported without fabricating a card. Key limitations: sparse station coverage, observation and forecast provenance constraints, short seasonal coverage, reused holdouts, no verified issuance timestamps, no pedestrian microclimate measurements, no independent route-choice outcomes, small route-pair set, and simulated rather than field GPS.",
    ]
    if sensitivity:
        speeds = sensitivity["walking_speed_sensitivity"]
        objectives = sensitivity["objective_weight_sensitivity"]
        ehes = sensitivity["ehe_component_sensitivity"]
        temporal = sensitivity["temporal_counterexample"]
        stat = temporal["temporal_evaluator_on_selected_paths"]
        report.extend(
            [
                "",
                "### Bounded synthetic sensitivity outcomes",
                "",
                "All rows below are deterministic mechanism experiments on one synthetic graph (one OD pair), not genuine Connaught Place sensitivity evidence. Runtime is a local single-run measurement and is not used for statistical inference.",
                "",
                "- Detour budgets 0%, 10%, 25% and 50% all selected the 195.57 m shortest path. The greener path is 51.2% longer, just outside the 50% cap; the independent control confirms the alternative becomes eligible at 52%. This is a fixture threshold check, not the requested genuine-OD detour sensitivity.",
                "- Walking speeds 3/4/5 km/h selected the 295.60 m green route in all cases. Durations were "
                + ", ".join(f"{r['duration_seconds']:.2f}s" for r in speeds)
                + "; EHES-min were "
                + ", ".join(f"{r['heat_exposure']:.2f}" for r in speeds)
                + "; PM2.5 concentration-time were "
                + ", ".join(f"{r['pm25_exposure']:.2f}" for r in speeds)
                + ". Faster speed reduced PM dose in this fixture, while heat exposure was non-monotone due to the changing timeline.",
                "- Forecast time-step settings 30/60/120s selected the same edges [4, 5] and yielded 31.52 EHES-min in this fixture; this is a label-bucket stability check only.",
                "- Objective preferences selected routes: "
                + "; ".join(f"{r['objective']}={r['edge_ids']}" for r in objectives)
                + ". Heat-dominant selected the greener detour; time-, pollution-, balanced- and mixed-weight objectives selected the shorter path under this context.",
                "- EHES weight variants and selected routes: "
                + "; ".join(
                    f"{r['component_weights']}={r['edge_ids']} (EHES-min {r['heat_exposure']:.2f})"
                    for r in ehes
                )
                + ". Geography-excluded selected the short route; other tested weights selected the green route. This tests sensitivity of the existing weighted index, not physiological validity.",
                "- Synthetic adaptation used an 8% score improvement and 10% extra walking time. The 3x3 (minimum improvement 2/5/10%; time cap 5/15/25%) grid rejected all 5% time-cap cases, accepted 2% and 5% thresholds at 15/25% caps, and rejected 10% improvement thresholds as insufficient. Separate controls returned identical-route, missing-coverage, excessive-time and insignificant-improvement statuses as expected. Production defaults were unchanged.",
                "",
                "### Controlled temporal counterexample and controls",
                "",
                f"On the changing synthetic heat timeline, the departure-only selection was edges {temporal['static_departure_selected']['edge_ids']} and temporal PURA selected {temporal['temporal_pura_selected']['edge_ids']}. Both selected paths were then evaluated with the same frozen temporal evaluator. Static-selected route: {stat['static_selected']['heat_exposure']:.2f} EHES-min / {stat['static_selected']['pm25_exposure']:.2f} PM2.5 concentration-time; temporal-selected route: {stat['temporal_selected']['heat_exposure']:.2f} EHES-min / {stat['temporal_selected']['pm25_exposure']:.2f} PM2.5 concentration-time. The temporal path incurred a 51.2% detour and lowered heat exposure while raising PM2.5 dose. Fixed expected exposures and route identities are asserted in `tests/test_phase10_sensitivity.py`. Constant-condition equivalence, a second departure period, horizon exhaustion and detour-budget controls are also recorded. Synthetic only; no field benefit claim.",
            ]
        )
    (base / "phase10_report.md").write_text("\n".join(report) + "\n", encoding="utf-8")

    limitations = """# Phase 10 limitations\n\n- Archived fixed-lead forecast data do not provide independently verified publication timestamps; assumed lead cutoffs cannot prove online availability.\n- OpenAQ station records and NOAA GHCNh observations are sparse point observations and do not validate street-scale environmental fields. Source-provider metadata and license terms vary; OpenAQ rows can have unspecified underlying provider/license.\n- The phase7b pollution and temperature evaluations use reused holdouts for exploratory refinement; no new untouched final evaluation was created.\n- No new prediction interval calibration or independent coverage evaluation was performed. Rejected registry cards and their gates remain authoritative.\n- Phase 8 route comparisons are small, historical and yielded identical paths. Zero differences and degenerate bootstrap intervals do not establish equivalence or benefit.\n- Ablation and synthetic route-choice sensitivity cases were not completed as empirical evidence.\n- Phase 9 GPS observations were simulated on a genuine graph; there is no mobile-device field accuracy evidence.\n- Runtime values have low sample counts and are local, not production-scale service-level evidence.\n- Sentinel-2, OSM and meteorological products retain their respective provider licenses, spatial resolutions and temporal support; they are not independent street-level pedestrian exposure measurements.\n"""
    limitations = limitations.replace(
        "- Ablation and synthetic route-choice sensitivity cases were not completed as empirical evidence.\n",
        "- Synthetic detour, speed, objective, EHES, adaptation, time-step and temporal experiments were completed as mechanism tests only; genuine OD sensitivity over frozen forecasts remains unavailable.\n",
    )
    limitations += "- Figures are vector SVG; no raster converter is installed, so PNG output was unavailable.\n"
    (base / "limitations.md").write_text(limitations, encoding="utf-8")

    reproduction = """# Reproducibility\n\nEnvironment: use the repository virtual environment (`venv`) and pinned `requirements*.txt`; Python dependency versions are recorded there. No acquisition command was run in Phase 10. All evaluations read retained local artifacts.\n\n## Commands executed\n\n```powershell\n.\\venv\\Scripts\\python.exe -m scripts.geoai_diagnostics --dataset data/processed/phase7b/pollution-regional/pm25/samples.jsonl.gz --dataset data/processed/phase7b/pollution-regional/pm10/samples.jsonl.gz --dataset data/processed/phase7b/thermal-regional/air_temperature/samples.jsonl.gz --output data/processed/phase10/geoai_diagnostics.json --seed 42\n.\\venv\\Scripts\\python.exe -m scripts.phase10_benchmark_analysis --input data/raw/routing-phase8/comparable-benchmark/results.json --output research/experiments/routing --seed 42 --bootstrap 2000\n.\\venv\\Scripts\\python.exe -m scripts.phase10_research_outputs\n```\n\nThe diagnostic JSON includes fingerprints, partitions, availability classifications, lag-feasibility counts and exploratory metric records. Routing output records source SHA-256, seed, bootstrap count and OD-cluster resampling. Phase 9 artifacts are immutable inputs. Provider values, live service timings and environment-specific runtime results can change; do not expect bitwise-identical timings. External source licensing and API terms must be checked before redistributing raw data. No secrets or private GPS histories are included.\n"""
    reproduction = reproduction.replace(
        ".\\venv\\Scripts\\python.exe -m scripts.phase10_research_outputs\n",
        ".\\venv\\Scripts\\python.exe -m scripts.phase10_research_outputs\n.\\venv\\Scripts\\python.exe -m scripts.phase10_sensitivity\n",
    )
    reproduction += "\nSynthetic configuration/results: `research/experiments/sensitivity/phase10_sensitivity.json`; sensitivity CSVs and SVGs are regenerated by the last command. PNG conversion was unavailable because no raster rendering package is installed.\n"
    (base / "reproducibility.md").write_text(reproduction, encoding="utf-8")


if __name__ == "__main__":
    main()
