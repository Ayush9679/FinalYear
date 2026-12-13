from datetime import UTC, datetime, timedelta

from app.ai.diagnostics import availability_audit, exploratory_refinement, safe_lag_features
from tests.test_geoai import synthetic_rows


def test_diagnostics_preserves_fixed_lead_research_restriction():
    rows = synthetic_rows()
    for row in rows:
        row.forecast_source |= {"product": "previous_runs", "availability_verified": False}
        row.initialized_at = None
        row.feature_available_at = row.valid_at - timedelta(hours=24)
    availability = availability_audit(rows)
    assert availability["classification"] == "retrospective_or_assumption_based"
    experiment = exploratory_refinement(rows)
    assert "forecast_publication_time_unverified" in experiment["approval_blockers"]


def test_lags_do_not_use_observation_after_cutoff():
    rows = synthetic_rows()[:2]
    rows[0].valid_at = datetime(2025, 1, 1, 12, tzinfo=UTC)
    rows[0].feature_available_at = rows[0].valid_at
    rows[1].valid_at = datetime(2025, 1, 1, 13, tzinfo=UTC)
    rows[1].feature_available_at = rows[1].valid_at - timedelta(hours=2)
    rows[0].observation.station = rows[1].observation.station = "same"
    lags, report = safe_lag_features(rows, (3,))
    assert lags[1]["lag_3h_mean"] is None
    assert report["unavailable_by_window"]["3"] >= 1
