"""Local station suite, without private customer archives in CI."""

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon_emhass_shadow" / "tools"))
import pv_regression as suite  # noqa: E402


def test_regression_metrics_do_not_cancel_errors():
    errors = suite.metrics(pd.Series([2.0, 22.0, 5.0]), pd.Series([14.0, 10.0, 5.0]))
    assert errors["mae"] == 8 and errors["bias_pct"] == 0
    assert errors["over_kwh"] == 12 and errors["large_misses"] == 2


def test_duplicate_snapshot_cannot_add_a_second_vote():
    case = {"station": "one", "period": "a", "start": "2026-01-01", "end": "2026-01-05", "step": 7}
    suite.validate([case, dict(case, period="b", start="2026-01-06", end="2026-01-08")])
    with pytest.raises(ValueError, match="overlap"):
        suite.validate([case, dict(case, period="b")])
    with pytest.raises(ValueError):
        suite.validate([])


def test_different_reference_dates_and_measurements_fail():
    day = pd.DataFrame(
        [
            {
                "station": "a",
                "period": "1",
                "date": "2026-03-10",
                "clean": True,
                "actual": 4.0,
                "forecast": 5.0,
            }
        ]
    )
    assert suite.compare(day, day)["reference"].iloc[0] == 5
    for bad in [day.assign(actual=1), day.assign(date="2026-02-01"), day.assign(clean=False)]:
        with pytest.raises(ValueError):
            suite.compare(day, bad)


def test_night_pairs_never_use_a_forecast_from_after_midnight():
    start = pd.Timestamp("2026-12-04", tz="UTC")
    assert suite.night_entry([{"issue_utc": start.isoformat()}], start) is None
    t = start - pd.Timedelta(hours=1)
    run = {
        "issue_utc": t.isoformat(),
        "starts_utc": pd.date_range(t, periods=25, freq="h").astype(str).tolist(),
    }
    for name in [
        "load_p50_used",
        "reserve_kwh_by_hour",
        "pv_p10_used",
        "pv_p50_used",
        "pv_p90_used",
    ]:
        run[name] = list(range(25))
    entry = suite.night_entry([run], start)
    assert entry["pv_p50_used"] == list(range(1, 25))


def test_stricter_soc_filter_is_an_offline_trial_only():
    frame = pd.DataFrame(
        {
            "pv_filter": ["keep", "keep", "keep", "snow_cover", "keep"],
            "export_kwh": [0.0, 0.0, 0.4, 0.0, 0.0],
            "soc_mean": [0.91, 0.4, 0.98, 0.97, 0.6],
            "soc_max": [0.92, 0.95, 0.99, 0.99, 0.65],
        }
    )
    trial = suite.strict_soc(frame)
    assert trial.pv_filter.tolist() == [
        "possible_curtailment",
        "possible_curtailment",
        "keep",
        "snow_cover",
        "keep",
    ]
    assert frame.pv_filter.iloc[0] == "keep"


def test_no_charge_regression_can_hide_a_reserve_shortfall():
    night = pd.DataFrame(
        [
            {
                "period": "a",
                "date": "2026-01-01",
                "synthetic_tariff": False,
                "candidate_below": 1,
                "candidate_unmet": 0.0,
            }
        ]
    )
    assert suite.check_nights(night, night) == []
    assert suite.check_nights(night.assign(candidate_below=2), night)
    with pytest.raises(ValueError):
        suite.check_nights(night.assign(synthetic_tariff=True), night)
