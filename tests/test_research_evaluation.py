"""Unit checks for research-only missing-aware metrics and clustered summaries."""

import pytest

from app.ai.research_evaluation import (
    paired_summary,
    regression_metrics,
    safe_percent_change,
    verify_chronological_separation,
)


def test_regression_metrics_exclude_missing_and_nonfinite_without_zero_imputation():
    result = regression_metrics([1, 3, None, 5, 2], [2, 1, 99, float("nan"), 2])
    assert result["n"] == 3 and result["excluded"] == 2
    assert result["mae"] == pytest.approx(1)
    assert result["rmse"] == pytest.approx((5 / 3) ** 0.5)
    assert result["bias"] == pytest.approx(-1 / 3)
    assert regression_metrics([1, 1], [1, 2])["r2"] is None
    assert regression_metrics([None], [1])["mae"] is None


def test_percentage_change_is_undefined_for_zero_or_missing_reference():
    assert safe_percent_change(100, 80) == pytest.approx(20)
    assert safe_percent_change(0, 0) is None
    assert safe_percent_change(None, 5) is None


def test_cluster_bootstrap_repeats_pairs_together_and_is_reproducible():
    rows = [
        {"pair": "a", "delta": -2.0},
        {"pair": "a", "delta": 0.0},
        {"pair": "b", "delta": 1.0},
        {"pair": "b", "delta": 0.0},
    ]
    first = paired_summary(rows, cluster="pair", difference="delta", seed=7, bootstrap=500)
    second = paired_summary(rows, cluster="pair", difference="delta", seed=7, bootstrap=500)
    assert first == second
    assert first["clusters"] == 2
    assert (first["improved"], first["equal"], first["worsened"]) == (1, 2, 1)
    assert first["cluster_bootstrap_mean_95ci"] is not None
    assert (
        paired_summary(rows[:2], cluster="pair", difference="delta")["cluster_bootstrap_mean_95ci"]
        is None
    )


def test_chronological_split_rejects_overlap_and_future_training():
    assert verify_chronological_separation([1, 2], [3, 4])["separated"]
    with pytest.raises(ValueError, match="leakage"):
        verify_chronological_separation([1, 3], [3, 4])
    with pytest.raises(ValueError, match="at least one"):
        verify_chronological_separation([], [1])
