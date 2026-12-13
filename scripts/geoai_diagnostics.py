"""Create a reproducible, read-only Phase 7C audit and exploratory report."""

import argparse
from pathlib import Path

from app.ai.diagnostics import (
    availability_audit,
    card_audit,
    dataset_diagnostics,
    exploratory_refinement,
    safe_lag_features,
)
from app.ai.expansion import read_dataset
from app.ai.registry import write_json
from app.core.config import get_settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, action="append", required=True)
    parser.add_argument(
        "--output", type=Path, default=Path("data/processed/phase7c/diagnostics.json")
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--skip-refinement",
        action="store_true",
        help="Write the numerical and availability audit without candidate fitting.",
    )
    args = parser.parse_args()
    if len(args.dataset) > 6:
        parser.error("Use at most six bounded input datasets.")
    settings = get_settings()
    datasets = []
    for source in args.dataset:
        rows = read_dataset(source)
        _, lag_report = safe_lag_features(rows)
        datasets.append(
            {
                "source": str(source),
                "dataset": dataset_diagnostics(rows),
                "forecast_availability": availability_audit(rows),
                "lag_feature_feasibility": lag_report,
                "exploratory_refinement": (
                    None if args.skip_refinement else exploratory_refinement(rows, seed=args.seed)
                ),
            }
        )
    report = {
        "phase": "7C",
        "purpose": "read-only diagnostics and exploratory refinements",
        "model_cards": card_audit(settings.ML_MODEL_DIRECTORY),
        "datasets": datasets,
        "registry_write": "none; experiments with unverified forecast publication remain ineligible",
    }
    write_json(args.output, report)
    print(args.output)


if __name__ == "__main__":
    main()
