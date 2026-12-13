"""Evidence-preserving Phase 7C diagnostics for local research artifacts.

The functions in this module deliberately do not alter a registry card.  They
make it possible to inspect rejected experiments and to run bounded, clearly
labelled exploratory comparisons without turning unverified archived forecasts
into operational inputs.
"""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import timedelta
from math import isfinite
from pathlib import Path

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge
from threadpoolctl import threadpool_limits

from app.ai.dataset import ONLINE_FEATURES, Sample, dataset_fingerprint, split
from app.ai.registry import catalog
from app.ai.training import metrics


def _finite_stats(values):
    data = np.asarray([value for value in values if value is not None and isfinite(value)])
    if not len(data):
        return {
            "n": 0,
            "min": None,
            "max": None,
            "mean": None,
            "median": None,
            "p05": None,
            "p95": None,
            "skewness": None,
        }
    center = data - data.mean()
    skew = float(np.mean(center**3) / np.std(data) ** 3) if len(data) > 2 and np.std(data) else None
    return {
        "n": len(data),
        "min": float(data.min()),
        "max": float(data.max()),
        "mean": float(data.mean()),
        "median": float(np.median(data)),
        "p05": float(np.quantile(data, 0.05)),
        "p95": float(np.quantile(data, 0.95)),
        "skewness": skew,
    }


def card_audit(root: Path) -> list[dict]:
    """Return only recorded card values; unavailable values remain ``None``."""
    result = []
    for card in catalog(root):
        evaluation = card.get("evaluation", {})
        temporal = evaluation.get("temporal_test", {})
        spatial = evaluation.get("spatial_test", {})
        baseline = card.get("chosen_baseline")
        result.append(
            {
                "model_id": card["id"],
                "status": card["status"],
                "target": card["target"],
                "algorithm": card.get("chosen_model"),
                "model_version": card.get("model_version"),
                "dataset_fingerprint": card.get("dataset_fingerprint"),
                "features": card.get("features", []),
                "split_counts": card.get("split_counts"),
                "gates": card.get("gates"),
                "approval_blockers": card.get("approval_blockers", []),
                "temporal_selected": temporal.get("selected"),
                "spatial_selected": spatial.get("selected"),
                "temporal_baseline": temporal.get("baselines", {}).get(baseline),
                "spatial_baseline": spatial.get("baselines", {}).get(baseline),
                "interval": card.get("interval"),
                "temporal_interval": temporal.get("interval"),
                "spatial_interval": spatial.get("interval"),
                "exact_approval_rule": "both held-out MAEs beat selected baseline; empirical coverage >= nominal - 0.05; online feature contract and verified forecast publication required",
            }
        )
    return result


def availability_audit(rows: list[Sample]) -> dict:
    products = defaultdict(int)
    verified = 0
    for row in rows:
        products[row.forecast_source.get("product", "unknown")] += 1
        verified += row.forecast_source.get("availability_verified") is True
    return {
        "rows": len(rows),
        "products": dict(products),
        "verified_publication_rows": verified,
        "unverified_publication_rows": len(rows) - verified,
        "classification": "verified_operational_candidate"
        if verified == len(rows)
        else "retrospective_or_assumption_based",
        "conservative_policy": "Fixed-lead Previous Runs rows use valid_at minus 24 hours as an assumed cutoff; it is not evidence of an online publication time.",
    }


def dataset_diagnostics(rows: list[Sample]) -> dict:
    if not rows:
        return {"rows": 0}
    targets = [row.observation.value for row in rows]
    missing = {
        field: sum(row.features.get(field) is None for row in rows) / len(rows)
        for field in sorted({name for row in rows for name in row.features})
    }
    by_station, by_month, by_hour = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in rows:
        by_station[row.observation.station].append(row.observation.value)
        by_month[row.valid_at.strftime("%Y-%m")].append(row.observation.value)
        by_hour[str(row.valid_at.hour)].append(row.observation.value)
    return {
        "rows": len(rows),
        "fingerprint": dataset_fingerprint(rows),
        "target": rows[0].observation.target,
        "stations": len(by_station),
        "days": len({row.valid_at.date() for row in rows}),
        "valid_from": min(row.valid_at for row in rows).isoformat(),
        "valid_to": max(row.valid_at for row in rows).isoformat(),
        "forecast_groups": len({row.feature_group for row in rows}),
        "target_distribution": _finite_stats(targets),
        "missing_feature_fraction": missing,
        "station_target_distribution": {
            key: _finite_stats(value) for key, value in sorted(by_station.items())
        },
        "monthly_target_distribution": {
            key: _finite_stats(value) for key, value in sorted(by_month.items())
        },
        "hourly_target_distribution": {
            key: _finite_stats(value) for key, value in sorted(by_hour.items())
        },
    }


def safe_lag_features(rows: list[Sample], hours=(1, 3, 6, 12, 24)) -> tuple[list[dict], dict]:
    """Create station history features using values known by each sample cutoff.

    A history entry is never used unless its observation timestamp is at or
    before ``feature_available_at``.  This is intentionally conservative.
    """
    station_times = defaultdict(list)
    for row in rows:
        station_times[row.observation.station].append(row.valid_at)
    station_times = {station: sorted(set(values)) for station, values in station_times.items()}
    sums = {station: [0.0] * (len(values) + 1) for station, values in station_times.items()}
    counts = {station: [0] * (len(values) + 1) for station, values in station_times.items()}

    def update(tree, index, increment):
        while index < len(tree):
            tree[index] += increment
            index += index & -index

    def prefix(tree, index):
        total = 0
        while index:
            total += tree[index]
            index -= index & -index
        return total

    generated, unavailable = [], defaultdict(int)
    ordered = sorted(rows, key=lambda item: (item.feature_available_at, item.valid_at, item.id))
    for row in ordered:
        station = row.observation.station
        times = station_times[station]
        sums_tree, counts_tree = sums[station], counts[station]
        upper = bisect_right(times, row.feature_available_at)
        record = {}
        for window in hours:
            lower = bisect_left(
                times,
                row.feature_available_at - timedelta(hours=window),
                0,
                upper,
            )
            count = prefix(counts_tree, upper) - prefix(counts_tree, lower)
            total = prefix(sums_tree, upper) - prefix(sums_tree, lower)
            if not count:
                unavailable[str(window)] += 1
                record[f"lag_{window}h_mean"] = None
            else:
                record[f"lag_{window}h_mean"] = float(total / count)
        generated.append(record)
        index = bisect_left(times, row.valid_at) + 1
        update(sums_tree, index, row.observation.value)
        update(counts_tree, index, 1)
    return generated, {
        "unavailable_by_window": dict(unavailable),
        "policy": "observation timestamp <= feature_available_at",
    }


def exploratory_refinement(rows: list[Sample], *, seed: int = 42) -> dict:
    """Bounded Phase 7C candidate comparison on the pre-existing split.

    This is exploratory because Phase 7B's held-out partitions were already
    inspected.  The result always retains the original-unverified-input
    limitation and is never registry eligible.
    """
    partitions = split(rows, seed)
    features = tuple(
        name for name in ONLINE_FEATURES if any(row.features.get(name) is not None for row in rows)
    )

    def xy(group):
        return np.asarray(
            [[row.features.get(name, np.nan) for name in features] for row in group], dtype=float
        ), np.asarray([row.observation.value for row in group], dtype=float)

    train_x, train_y = xy(partitions["train"])
    medians = np.nanmedian(train_x, axis=0)

    def fill(value):
        return np.where(np.isnan(value), medians, value)

    candidates = {
        "ridge": Ridge(alpha=10),
        "hist_gradient_boosting": HistGradientBoostingRegressor(
            max_iter=5,
            max_leaf_nodes=4,
            l2_regularization=1.0,
            early_stopping=True,
            random_state=seed,
        ),
    }
    with threadpool_limits(limits=1):
        candidates["ridge"].fit(fill(train_x), train_y)
        # HistGradientBoosting is deliberately fit to a deterministic bounded
        # training subsample.  It is an exploratory screen, not a replacement
        # for a fully tuned production experiment on a workstation.
        stride = max(1, int(np.ceil(len(train_y) / 10_000)))
        candidates["hist_gradient_boosting"].fit(fill(train_x[::stride]), train_y[::stride])
    outcome = {
        "target": rows[0].observation.target,
        "features": list(features),
        "hist_gradient_training_rows": int(len(train_y[::stride])),
        "evaluation_status": "exploratory_reused_phase7b_holdout",
        "approval_blockers": [
            "fixed_lead_research_inputs_not_supported_online",
            "forecast_publication_time_unverified",
            "previous_final_holdout_reused",
        ],
        "results": {},
    }
    for name in ("temporal_test", "spatial_test"):
        x, y = xy(partitions[name])
        raw = np.asarray(
            [row.features.get("temperature_2m", np.nan) for row in partitions[name]], dtype=float
        )
        entries = {
            key: metrics(y, candidate.predict(fill(x))) for key, candidate in candidates.items()
        }
        if outcome["target"] == "air_temperature":
            entries["raw_provider"] = metrics(y, raw)
        outcome["results"][name] = entries
    return outcome
