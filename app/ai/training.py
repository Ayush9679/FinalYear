from collections import defaultdict
from datetime import timedelta
from importlib.metadata import version
from math import ceil
from time import perf_counter

import numpy as np
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import Ridge
from threadpoolctl import threadpool_limits

from app.ai.dataset import MAX_ROWS, ONLINE_FEATURES, Gates, dataset_fingerprint, readiness, split


def metrics(y, prediction):
    residual = np.asarray(prediction) - np.asarray(y)
    squared = np.square(residual)
    variance = float(np.var(y))
    return {
        "n": len(residual),
        "mae": float(np.mean(np.abs(residual))),
        "rmse": float(np.sqrt(np.mean(squared))),
        "bias": float(np.mean(residual)),
        "median_absolute_error": float(np.median(np.abs(residual))),
        "absolute_error_p90": float(np.quantile(np.abs(residual), 0.9)),
        "r2": float(1 - np.mean(squared) / variance) if variance else None,
    }


def calibrate(y, pred, groups, coverage):
    blocks = defaultdict(float)
    for actual, predicted, group in zip(y, pred, groups, strict=True):
        blocks[group] = max(blocks[group], abs(float(actual - predicted)))
    residuals = sorted(blocks.values())
    index = ceil((len(residuals) + 1) * coverage)
    if index > len(residuals) or index < 1:
        raise ValueError("Insufficient calibration blocks for the selected interval coverage.")
    return residuals[index - 1], len(blocks)


def interval_metrics(y, pred, radius):
    return {
        "empirical_coverage": float(np.mean(np.abs(np.asarray(y) - pred) <= radius)),
        "mean_width": 2 * radius,
        "n": len(y),
    }


def encode_model(model):
    if isinstance(model, Ridge):
        return {
            "kind": "ridge",
            "coefficients": model.coef_.tolist(),
            "intercept": float(model.intercept_),
        }
    return {
        "kind": "random_forest",
        "trees": [
            {
                "left": tree.tree_.children_left.tolist(),
                "right": tree.tree_.children_right.tolist(),
                "feature": tree.tree_.feature.tolist(),
                "threshold": tree.tree_.threshold.tolist(),
                "value": tree.tree_.value[:, 0, 0].tolist(),
            }
            for tree in model.estimators_
        ],
    }


def groups_report(rows, y, predictions, radius):
    partitions = defaultdict(list)
    midpoint = np.median(y)
    for index, row in enumerate(rows):
        lead = row.features["lead_hours"]
        for label in (
            f"location:{row.observation.station}",
            f"lead:{'0-6' if lead <= 6 else '6-24' if lead <= 24 else '24+'}",
            f"month:{row.valid_at:%Y-%m}",
            f"target_band:{'below_split_median' if y[index] < midpoint else 'at_or_above_split_median'}",
        ):
            partitions[label].append(index)
    return {
        label: metrics(y[indices], predictions[indices])
        | interval_metrics(y[indices], predictions[indices], radius)
        for label, indices in sorted(partitions.items())
    }


def train(
    rows,
    gates: Gates,
    *,
    seed=42,
    coverage=0.9,
    features=ONLINE_FEATURES,
    candidates=("ridge", "random_forest"),
    tree_count=32,
    depth=6,
    ridge_alpha=10.0,
):
    started = perf_counter()
    if (
        not 0.8 <= coverage <= 0.95
        or not 8 <= tree_count <= 64
        or not 2 <= depth <= 8
        or not 0 < ridge_alpha <= 10000
    ):
        raise ValueError("Unsupported training budget or coverage.")
    if (
        not 1 <= len(features) <= 32
        or len(set(features)) != len(features)
        or not set(candidates) <= {"ridge", "random_forest"}
        or not candidates
    ):
        raise ValueError("Invalid feature or model selection.")
    targets = {row.observation.target for row in rows}
    predictor_products = {row.forecast_source.get("product") for row in rows}
    report = readiness(rows, gates)
    if len(rows) > MAX_ROWS or len({row.id for row in rows}) != len(rows):
        raise ValueError("Training requires a bounded set of unique samples.")
    if len(targets) != 1 or report["blockers"]:
        raise ValueError("Dataset does not satisfy the training gate.")
    if len(predictor_products) != 1:
        raise ValueError("Train a separate experiment for each predictor product.")
    (target,) = targets
    if target == "heat_index":
        raise ValueError("Heat index is derived, not trained.")
    if target == "air_temperature" and any(
        row.features.get("temperature_2m") is None for row in rows
    ):
        raise ValueError(
            "An air temperature correction comparison requires the raw forecast on every row."
        )
    splits = split(rows, seed)
    if any(len(group) < gates.split_rows for group in splits.values()):
        raise ValueError("Too few eligible rows after chronological and spatial group purging.")
    if len({row.feature_group for row in splits["calibration"]}) < gates.calibration_runs:
        raise ValueError("Too few calibration forecast blocks.")

    def xy(group):
        return (
            np.array(
                [
                    [
                        row.features.get(name, np.nan)
                        if row.features.get(name) is not None
                        else np.nan
                        for name in features
                    ]
                    for row in group
                ]
            ),
            np.array([row.observation.value for row in group]),
        )

    x, y = xy(splits["train"])
    if np.isnan(x).all(axis=0).any():
        raise ValueError("At least one selected feature is entirely absent from training.")
    medians = np.nanmedian(x, axis=0)
    lower, upper = np.nanmin(x, axis=0), np.nanmax(x, axis=0)

    def impute(raw):
        return np.where(np.isnan(raw), medians, raw)

    prepared = impute(x)
    upper_observed = float(np.quantile(y, 0.9))
    fixed_lead = predictor_products == {"previous_runs"}
    bias_correction = (
        float(np.mean(y - x[:, features.index("temperature_2m")]))
        if target == "air_temperature" and "temperature_2m" in features
        else None
    )
    models = {
        "ridge": Ridge(alpha=ridge_alpha),
        "random_forest": RandomForestRegressor(
            n_estimators=tree_count,
            max_depth=depth,
            min_samples_leaf=3,
            n_jobs=1,
            random_state=seed,
        ),
    }
    models = {key: models[key] for key in candidates}
    base_mean = float(y.mean())
    # Preserve hour-of-day climatology where enough training rows exist.
    hourly = defaultdict(list)
    by_station = defaultdict(list)
    for row in splits["train"]:
        hourly[row.valid_at.hour].append(row.observation.value)
        by_station[row.observation.station].append(row.observation.value)
    climatology = {
        hour: float(np.mean(values)) for hour, values in hourly.items() if len(values) >= 3
    }
    station_mean = {station: float(np.mean(values)) for station, values in by_station.items()}

    def reference(group):
        candidates = {
            "training_mean": np.full(len(group), base_mean),
            "training_hourly_climatology": np.array(
                [climatology.get(row.valid_at.hour, base_mean) for row in group]
            ),
            "training_station_climatology": np.array(
                [station_mean.get(row.observation.station, base_mean) for row in group]
            ),
        }
        if target == "air_temperature":
            candidates["raw_provider"] = np.array([row.features["temperature_2m"] for row in group])
            if bias_correction is not None:
                candidates["historical_bias_correction"] = (
                    candidates["raw_provider"] + bias_correction
                )
        return candidates

    with threadpool_limits(limits=1):
        for model in models.values():
            model.fit(prepared, y)
        vx, vy = xy(splits["validation"])
        validation = {
            name: metrics(vy, model.predict(impute(vx))) for name, model in models.items()
        }
        baseline_validation = {
            name: metrics(vy, prediction)
            for name, prediction in reference(splits["validation"]).items()
        }
        winner = min(validation, key=lambda name: (validation[name]["mae"], name))
        baseline = min(
            baseline_validation, key=lambda name: (baseline_validation[name]["mae"], name)
        )
        model = models[winner]
        cx, cy = xy(splits["calibration"])
        radius, blocks = calibrate(
            cy,
            model.predict(impute(cx)),
            [row.feature_group for row in splits["calibration"]],
            coverage,
        )
        evaluation = {}
        predictions = []
        robustness = {}
        masks = {}
        feature_importance = {}
        rng = np.random.default_rng(seed)
        for name in ("temporal_test", "spatial_test"):
            group = splits[name]
            tx, ty = xy(group)
            fitted = impute(tx)
            pred = model.predict(fitted)
            evaluation[name] = {
                "selected": metrics(ty, pred),
                "models": {
                    key: metrics(ty, value.predict(fitted)) for key, value in models.items()
                },
                "baselines": {key: metrics(ty, value) for key, value in reference(group).items()},
                "interval": interval_metrics(ty, pred, radius),
                "strata": groups_report(group, ty, pred, radius),
                "upper_tail_threshold": upper_observed,
            }
            tail = ty >= upper_observed
            evaluation[name]["upper_tail"] = (
                metrics(ty[tail], pred[tail]) | interval_metrics(ty[tail], pred[tail], radius)
                if tail.any()
                else None
            )
            predictions.extend(
                {
                    "sample_id": row.id,
                    "split": name,
                    "target": float(actual),
                    "prediction": float(estimate),
                    "lower": float(estimate - radius),
                    "upper": float(estimate + radius),
                }
                for row, actual, estimate in zip(group, ty, pred, strict=True)
            )
            conditions = {
                str(fraction): rng.random(tx.shape) < fraction for fraction in (0.1, 0.3, 0.5)
            }
            if fixed_lead:
                center = group[int(rng.integers(0, len(group)))].valid_at
                contiguous = [
                    center <= row.valid_at < center + timedelta(hours=24) for row in group
                ]
                conditions["24h_gap"] = np.repeat(
                    np.asarray(contiguous)[:, None], tx.shape[1], axis=1
                )
            for condition, missing in conditions.items():
                corrupted = np.where(missing, np.nan, tx)
                simulated = model.predict(impute(corrupted))
                key = f"{name}:{condition}"
                robustness[key] = (
                    metrics(ty, simulated)
                    | interval_metrics(ty, simulated, radius)
                    | {
                        "masked_feature_fraction": float(missing.mean()),
                        "required_input_abstention_fraction": float(missing.any(axis=1).mean()),
                    }
                )
                if fixed_lead:
                    masks[key] = {
                        "shape": list(missing.shape),
                        "packed_bits_hex": np.packbits(missing).tobytes().hex(),
                    }
            if name == "spatial_test":
                for i, field in enumerate(features):
                    shuffled = fitted.copy()
                    shuffled[:, i] = rng.permutation(shuffled[:, i])
                    feature_importance[field] = (
                        metrics(ty, model.predict(shuffled))["mae"]
                        - evaluation[name]["selected"]["mae"]
                    )

    approved_tests = all(
        item["selected"]["mae"] < item["baselines"][baseline]["mae"]
        and item["interval"]["empirical_coverage"] >= coverage - 0.05
        for item in evaluation.values()
    )
    online = tuple(features) == ONLINE_FEATURES and target != "land_surface_temperature"
    blockers = []
    if report["synthetic"]:
        blockers.append("synthetic_pipeline_test")
    if not approved_tests:
        blockers.append("baseline_or_calibration_gate")
    if not online:
        blockers.append("online_feature_contract_unavailable")
    if fixed_lead:
        blockers.append("fixed_lead_research_inputs_not_supported_online")
    if not all(row.forecast_source.get("availability_verified") is True for row in rows):
        blockers.append("forecast_publication_time_unverified")
    if gates != Gates():
        blockers.append("custom_sufficiency_gate")
    # Do not approve models with few independent held-out sites or forecast runs.
    spatial_rows = splits["spatial_test"]
    if len({row.observation.station for row in spatial_rows}) < 2 or any(
        len({row.feature_group for row in splits[name]}) < 10
        for name in ("temporal_test", "spatial_test")
    ):
        blockers.append("limited_independent_holdout")
    domain = {
        "evaluated_points": list(
            {
                (row.observation.point.latitude, row.observation.point.longitude)
                for row in spatial_rows
            }
        ),
        "evaluated_months": sorted({row.valid_at.month for row in spatial_rows}),
        "valid_from": min(row.valid_at for row in spatial_rows).isoformat(),
        "valid_to": max(row.valid_at for row in spatial_rows).isoformat(),
        "feature_min": lower.tolist(),
        "feature_max": upper.tolist(),
        "scope": "held_out_station_vicinity",
    }
    domain["evaluated_points"].sort()
    return {
        "target": target,
        "model": encode_model(model),
        "model_version": "geoai-fixed-lead-v1" if fixed_lead else "geoai-baseline-v1",
        "features": list(features),
        "imputer_medians": medians.tolist(),
        "dataset_fingerprint": dataset_fingerprint(rows),
        **(
            {"prediction_horizon_hours": 24, "nominal_predictor_lead_hours": 48}
            if fixed_lead
            else {}
        ),
        "readiness": report,
        "split": {name: [row.id for row in items] for name, items in splits.items()},
        "split_counts": {
            name: {
                "rows": len(items),
                "locations": len({r.observation.station for r in items}),
                "forecast_blocks": len({r.feature_group for r in items}),
                "first_valid": min(r.valid_at for r in items).isoformat(),
                "last_valid": max(r.valid_at for r in items).isoformat(),
                "station_ids": sorted({r.observation.station for r in items}),
            }
            for name, items in splits.items()
        },
        "gates": gates.model_dump(),
        "validation": validation,
        "baseline_validation": baseline_validation,
        "chosen_model": winner,
        "chosen_baseline": baseline,
        "evaluation": evaluation,
        "interval": {
            "nominal_coverage": coverage,
            "radius": radius,
            "calibration_blocks": blocks,
            "calibration_samples": len(cy),
            "method": "split conformal absolute residual maxima by UTC-day proxy block"
            if fixed_lead
            else "split conformal absolute residual maxima by forecast block",
        },
        "domain": domain,
        "approval_blockers": blockers,
        "eligible_for_approval": not blockers,
        "feature_importance": {
            "method": "held-out spatial permutation MAE increase; association only",
            "values": feature_importance,
            "tree_impurity_importance": dict(
                zip(features, model.feature_importances_.tolist(), strict=True)
            )
            if isinstance(model, RandomForestRegressor)
            else None,
        },
        "robustness": {
            "method": "seeded simulated test-feature removal with training medians",
            "results": robustness,
            "masks": masks,
        },
        "configuration": {
            "seed": seed,
            "tree_count": tree_count,
            "tree_depth": depth,
            "ridge_alpha": ridge_alpha,
        },
        "software": {key: version(key) for key in ("numpy", "scipy", "scikit-learn")},
        "limitations": [
            "Station/cell-level evaluation does not establish street-level accuracy.",
            "Conformal empirical coverage can degrade under dependence and distribution shift.",
        ],
        "runtime_seconds": perf_counter() - started,
    }, predictions
