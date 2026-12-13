"""Research-only, missing-aware statistics for paired environmental benchmarks."""

from collections import defaultdict
from random import Random
from statistics import mean, median

import numpy as np


def regression_metrics(actual, predicted):
    """Return regression metrics over finite pairs, retaining unavailable counts."""
    pairs = [
        (float(y), float(p))
        for y, p in zip(actual, predicted, strict=True)
        if y is not None and p is not None and np.isfinite(y) and np.isfinite(p)
    ]
    if not pairs:
        return {
            "n": 0,
            "excluded": len(actual),
            "mae": None,
            "rmse": None,
            "bias": None,
            "r2": None,
        }
    y, p = np.asarray(pairs, dtype=float).T
    residual = p - y
    variance = float(np.sum((y - y.mean()) ** 2))
    return {
        "n": int(len(y)),
        "excluded": int(len(actual) - len(y)),
        "mae": float(np.mean(np.abs(residual))),
        "rmse": float(np.sqrt(np.mean(residual**2))),
        "bias": float(np.mean(residual)),
        "r2": float(1 - np.sum(residual**2) / variance) if variance > 0 else None,
    }


def paired_summary(rows, *, cluster, difference, seed=42, bootstrap=2000):
    """Summarize paired differences; resample independent clusters, not rows."""
    usable = [
        row for row in rows if row.get(cluster) is not None and row.get(difference) is not None
    ]
    values = [float(row[difference]) for row in usable]
    if not values:
        return {
            "n": 0,
            "clusters": 0,
            "mean": None,
            "median": None,
            "q1": None,
            "q3": None,
            "improved": 0,
            "equal": 0,
            "worsened": 0,
            "cluster_bootstrap_mean_95ci": None,
        }
    groups = defaultdict(list)
    for row in usable:
        groups[row[cluster]].append(float(row[difference]))
    ordered = np.asarray(values)
    boot_ci = None
    if len(groups) >= 2 and bootstrap > 0:
        cluster_values = [groups[key] for key in sorted(groups, key=str)]
        rng = Random(seed)
        samples = []
        for _ in range(bootstrap):
            selected = [cluster_values[rng.randrange(len(cluster_values))] for _ in cluster_values]
            samples.append(mean(value for group in selected for value in group))
        boot_ci = [float(x) for x in np.quantile(samples, [0.025, 0.975])]
    tolerance = 1e-12
    return {
        "n": len(values),
        "clusters": len(groups),
        "mean": mean(values),
        "median": median(values),
        "q1": float(np.quantile(ordered, 0.25)),
        "q3": float(np.quantile(ordered, 0.75)),
        "improved": sum(value < -tolerance for value in values),
        "equal": sum(abs(value) <= tolerance for value in values),
        "worsened": sum(value > tolerance for value in values),
        "cluster_bootstrap_mean_95ci": boot_ci,
        "bootstrap_method": "resample OD-pair clusters with replacement; percentile interval",
        "seed": seed,
        "bootstrap_replicates": bootstrap,
    }


def safe_percent_change(reference, candidate):
    """Positive means reduction; zero or unavailable references are undefined."""
    if (
        reference is None
        or candidate is None
        or not np.isfinite(reference)
        or not np.isfinite(candidate)
    ):
        return None
    if reference == 0:
        return None
    return (reference - candidate) / abs(reference) * 100


def verify_chronological_separation(train_times, evaluation_times):
    """Fail closed unless training observations precede evaluation observations."""
    train = [value for value in train_times if value is not None]
    evaluation = [value for value in evaluation_times if value is not None]
    if not train or not evaluation:
        raise ValueError("Both partitions need at least one timestamp.")
    if max(train) >= min(evaluation):
        raise ValueError("Chronological leakage: training reaches evaluation period.")
    return {"train_last": max(train), "evaluation_first": min(evaluation), "separated": True}
