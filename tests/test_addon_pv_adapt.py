"""Forecast selection against past measurements, with time and quality boundaries."""

import sys
from pathlib import Path

import pandas as pd
import pytest

ADDON = Path(__file__).resolve().parents[1] / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "app"))
sys.path.insert(0, str(ADDON / "tools"))
import ensemble_v3 as ensemble  # noqa: E402
import pv_adapt_experiment  # noqa: E402

DAY = pd.Timestamp("2026-12-01", tz="UTC")


def run(day, level=1.0):
    hours = pd.date_range(day + pd.Timedelta(hours=6), periods=8, freq="h")
    return {
        "issue_utc": day.isoformat(),
        "starts_utc": [t.isoformat() for t in hours],
        "pv_scope": "site",
        "pv_trace": {"weather_name": "file", "stale": False, "provider": "auto"},
        "baseline_kw": [level] * 8,
        "pv_p50_used": [level] * 8,
        "pv_p10_used": [0.5] * 8,
        "pv_p90_used": [3.0] * 8,
        "cloud_pct": [55.0] * 8,
        "ecmwf_kw": [2.0] * 8,
        "physical_kw": [3.0] * 8,
        "prior_kw": [level] * 8,
        "pv_p10_before_calibration": [0.5] * 8,
        "pv_p90_before_calibration": [3.0] * 8,
    }


def test_stale_uses_last_fresh_same_vintage_by_instant_without_raising_reserve_forecast():
    previous = run(DAY, 2.0)
    now = run(DAY + pd.Timedelta(hours=3))
    now["pv_trace"]["stale"] = True
    values, detail = ensemble.retain_fresh([previous], now, [1.0] * 8, [0.5] * 8, [1.8] * 8)
    assert values == [1.8] * 5 + [1.0] * 3
    assert detail["hours"] == 5
    for bad in [
        dict(previous, pv_scope="other"),
        dict(previous, pv_available=False),
        dict(previous, pv_trace=dict(previous["pv_trace"], stale=True)),
        dict(previous, pv_trace=dict(previous["pv_trace"], weather_name="older")),
        dict(previous, issue_utc=(DAY - pd.Timedelta(hours=7)).isoformat()),
        dict(previous, issue_utc=(DAY + pd.Timedelta(hours=4)).isoformat()),
    ]:
        assert ensemble.retain_fresh([bad], now, [1.0] * 8, [0.5] * 8, [3.0] * 8)[0] == [1.0] * 8


def history(value):
    past = [run(DAY + pd.Timedelta(days=i)) for i in range(16)]
    idx = pd.to_datetime([t for row in past for t in row["starts_utc"]])
    return past, run(DAY + pd.Timedelta(days=16)), pd.Series(value, index=idx)


def adapt(past, now, actual):
    return pv_adapt_experiment.adapt(past, now, actual, [1.0] * 8, [0.5] * 8, [3.0] * 8, "UTC")


def test_promote_only_with_local_out_of_sample_evidence_and_no_future_or_duplicate_votes():
    past, now, y = history(2.0)
    predicted, info = adapt(past, now, y)
    assert 1 < predicted[0] <= 2 and info["active"] == 8
    assert (
        adapt(past, now, pd.concat([y, pd.Series(0.0, index=pd.to_datetime(now["starts_utc"]))]))[0]
        == predicted
    )
    assert adapt(past[:2] * 20, now, y)[0] == [1.0] * 8
    assert adapt(past, dict(now, pv_scope="other"), y)[0] == [1.0] * 8
    assert adapt(past, dict(now, cloud_pct=[99.0] * 8), y)[0] == [1.0] * 8
    y.iloc[-40:] = 1.0
    assert adapt(past, now, y)[0] == [1.0] * 8


def test_station_can_correct_bias_without_an_alternative_provider():
    past, now, y = history(1.3)
    for entry in past + [now]:
        entry.pop("ecmwf_kw")
        entry.pop("physical_kw")
    values, _ = adapt(past, now, y)
    assert 1 < values[0] <= 1.31
    assert adapt(past, now, y.dropna().iloc[:0])[0] == [1.0] * 8


def test_p10_is_only_lowered_when_recent_independent_hours_confirm_undercoverage():
    past, now, y = history(0.2)
    result, info = ensemble.calibrate_lower(past, now, y, [0.5] * 8)
    assert result[0] == pytest.approx(0.2)
    assert info["active"] == 8
    y.iloc[-24:] = 0.9
    assert ensemble.calibrate_lower(past, now, y, [0.5] * 8)[0] == [0.5] * 8


def test_one_large_win_does_not_promote_a_losing_week():
    past, now, y = history(2.0)
    y.iloc[-56:] = 1.0
    y.iloc[-8:] = 3.0
    assert adapt(past, now, y)[0] == [1.0] * 8


def test_three_recent_bad_days_alone_do_not_override_a_week_of_p10_validation():
    past, now, y = history(0.2)
    y.iloc[-56:-24] = 1.0
    assert ensemble.calibrate_lower(past, now, y, [0.5] * 8)[0] == [0.5] * 8


def test_cache_does_not_override_retrained_model_or_an_active_nowcast():
    previous = run(DAY, 2.0)
    now = run(DAY + pd.Timedelta(hours=3))
    now["pv_trace"].update(stale=True, nowcast=True, version="new")
    previous["pv_trace"]["version"] = "old"
    values, _ = ensemble.retain_fresh([previous], now, [1.0] * 8, [0.5] * 8, [3.0] * 8)
    assert values == [1.0] * 8
    now["starts_utc"] = previous["starts_utc"]
    now["pv_trace"]["version"] = "old"
    values, _ = ensemble.retain_fresh([previous], now, [1.0] * 8, [0.5] * 8, [3.0] * 8)
    assert values == [1.0, 1.0] + [2.0] * 6


def test_improving_average_error_cannot_buy_more_overprediction_in_training():
    past, now, y = history(2.)
    # Occasional severe overestimates in training are absent from the validation week.
    # A method that worsens them must not lead to a smaller night charge.
    y.iloc[:8] = .2
    values, _ = adapt(past, now, y)
    assert values == [1.]*8


def test_a_model_selected_to_fix_underestimation_cannot_cut_the_forecast():
    past, now, y = history(2.)
    now["ecmwf_kw"][0] = .1
    values, info = adapt(past, now, y)
    assert values[0] == 1. and values[1:] == [2.] * 7
    assert info["active"] == 7
