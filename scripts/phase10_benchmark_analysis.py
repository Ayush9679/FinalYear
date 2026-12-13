"""Offline paired analysis of the retained Phase 8 comparable PURA benchmark."""

import argparse
import csv
import json
from collections import defaultdict
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from app.ai.research_evaluation import paired_summary, safe_percent_change


def analyze(source: Path, output: Path, *, seed=42, bootstrap=2000):
    raw = source.read_bytes()
    data = json.loads(raw)
    comparisons = []
    for row in data["results"]:
        if row.get("status") != "available" or "comparison" not in row:
            continue
        static, temporal = row["static"], row["temporal"]
        comparison = row["comparison"]
        comparisons.append(
            {
                "pair": row["pair"],
                "departure": row["departure"],
                "strategy": row["mode"],
                "status": row["status"],
                "identical_route": comparison["identical_route"],
                "static_distance_m": static["distance_m"],
                "temporal_distance_m": temporal["distance_m"],
                "distance_difference_m": comparison["distance_difference_m"],
                "detour_percent": safe_percent_change(
                    -static["distance_m"], -temporal["distance_m"]
                ),
                "static_duration_seconds": static["duration_seconds"],
                "temporal_duration_seconds": temporal["duration_seconds"],
                "duration_difference_seconds": temporal["duration_seconds"]
                - static["duration_seconds"],
                "static_heat_ehes_minutes": static["experimental_heat_exposure_score_minutes"],
                "temporal_heat_ehes_minutes": temporal["experimental_heat_exposure_score_minutes"],
                "heat_difference_ehes_minutes": comparison[
                    "experimental_heat_exposure_score_minutes_difference"
                ],
                "heat_reduction_percent": comparison[
                    "experimental_heat_exposure_score_minutes_reduction_percent"
                ],
                "static_pm25_ug_min_m3": static["modeled_pm25_exposure_ug_min_m3"],
                "temporal_pm25_ug_min_m3": temporal["modeled_pm25_exposure_ug_min_m3"],
                "pm25_difference_ug_min_m3": comparison[
                    "modeled_pm25_exposure_ug_min_m3_difference"
                ],
                "pm25_reduction_percent": comparison[
                    "modeled_pm25_exposure_ug_min_m3_reduction_percent"
                ],
                "static_pm10_ug_min_m3": static["modeled_pm10_exposure_ug_min_m3"],
                "temporal_pm10_ug_min_m3": temporal["modeled_pm10_exposure_ug_min_m3"],
                "pm10_difference_ug_min_m3": comparison[
                    "modeled_pm10_exposure_ug_min_m3_difference"
                ],
                "pm10_reduction_percent": comparison[
                    "modeled_pm10_exposure_ug_min_m3_reduction_percent"
                ],
                "static_heat_coverage": static["environmental_coverage"]["heat"],
                "temporal_heat_coverage": temporal["environmental_coverage"]["heat"],
                "static_pm25_coverage": static["environmental_coverage"]["pm25"],
                "temporal_pm25_coverage": temporal["environmental_coverage"]["pm25"],
                "static_selection_ms": row.get("static_selection_ms"),
                "temporal_selection_ms": row.get("temporal_selection_ms"),
                "search_limited": bool(
                    row.get("static_search_limited")
                    or row.get("temporal_search", {}).get("limited")
                ),
            }
        )
    by_strategy = defaultdict(list)
    for row in comparisons:
        by_strategy[row["strategy"]].append(row)
    summaries = {}
    for strategy, rows in sorted(by_strategy.items()):
        metrics = {}
        for field in (
            "heat_difference_ehes_minutes",
            "pm25_difference_ug_min_m3",
            "pm10_difference_ug_min_m3",
            "distance_difference_m",
            "duration_difference_seconds",
        ):
            metrics[field] = paired_summary(
                rows, cluster="pair", difference=field, seed=seed, bootstrap=bootstrap
            )
        summaries[strategy] = {
            "paired_comparisons": len(rows),
            "unique_od_pairs": len({row["pair"] for row in rows}),
            "identical_route_count": sum(row["identical_route"] for row in rows),
            "distinct_route_count": sum(not row["identical_route"] for row in rows),
            "search_limited_count": sum(row["search_limited"] for row in rows),
            "metrics": metrics,
        }
    output.mkdir(parents=True, exist_ok=True)
    with (output / "paired_routing_results.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(comparisons[0]) if comparisons else [])
        writer.writeheader()
        writer.writerows(comparisons)
    report = {
        "study": "Phase 8 retained static-at-departure versus temporal PURA paired benchmark",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "source_path": str(source),
        "source_sha256": sha256(raw).hexdigest(),
        "source_fingerprint": data["configuration"]["dataset_id"],
        "seed": seed,
        "bootstrap_replicates": bootstrap,
        "bootstrap_unit": "OD pair; keeps repeated departure/objective comparisons clustered",
        "evaluation_policy": data["configuration"]["evaluation"],
        "input_status_counts": data["summary"],
        "matched_rows": len(comparisons),
        "by_strategy": summaries,
        "interpretation_limit": "This is a secondary analysis of a previously inspected Phase 8 holdout and therefore exploratory, not independent final confirmation.",
    }
    (output / "paired_routing_summary.json").write_text(json.dumps(report, indent=2))
    write_figure(comparisons, output / "phase8_paired_results.svg")
    print(
        json.dumps(
            {"output": str(output), "matched_rows": len(comparisons), "strategies": summaries},
            indent=2,
        )
    )


def write_figure(rows, path):
    strategies = sorted({row["strategy"] for row in rows})
    width, height = 820, 150 + 82 * len(strategies)
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="white"/>',
        "<style>text{font-family:Arial,sans-serif;fill:#1f2937}.title{font-size:20px;font-weight:bold}.label{font-size:14px}.small{font-size:12px;fill:#4b5563}</style>",
        '<text x="40" y="40" class="title">Static-at-departure vs temporal PURA: retained Phase 8 pairs</text>',
        '<text x="40" y="68" class="small">Same frozen forecast evaluator; each dot marks the identical-route fraction.</text>',
    ]
    x0, x1 = 270, 730
    for index, strategy in enumerate(strategies):
        group = [row for row in rows if row["strategy"] == strategy]
        y = 115 + index * 82
        fraction = sum(row["identical_route"] for row in group) / len(group) if group else 0
        x = x0 + fraction * (x1 - x0)
        parts.extend(
            [
                f'<text x="40" y="{y + 5}" class="label">{strategy}</text>',
                f'<line x1="{x0}" y1="{y}" x2="{x1}" y2="{y}" stroke="#d1d5db" stroke-width="10" stroke-linecap="round"/>',
                f'<circle cx="{x:.1f}" cy="{y}" r="9" fill="#176b87"/>',
                f'<text x="{x1 + 18}" y="{y + 5}" class="label">{sum(row["identical_route"] for row in group)}/{len(group)} identical</text>',
            ]
        )
    parts.append(
        '<text x="270" y="95" class="small">0%</text><text x="700" y="95" class="small">100%</text>'
    )
    parts.append(
        '<text x="40" y="'
        + str(height - 24)
        + '" class="small">A route-selection tie in these samples; not evidence that temporal routing has no value in other regimes.</text>'
    )
    parts.append("</svg>")
    path.write_text("\n".join(parts), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("data/raw/routing-phase8/comparable-benchmark/results.json"),
    )
    parser.add_argument("--output", type=Path, default=Path("research/experiments/routing"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--bootstrap", type=int, default=2000)
    args = parser.parse_args()
    analyze(args.input, args.output, seed=args.seed, bootstrap=args.bootstrap)
