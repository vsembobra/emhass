"""Offline replay invariants for the Solar Reserve lab."""

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon_emhass_shadow" / "tools"))
import plan_lab as lab  # noqa: E402


def test_forecast_uses_only_prior_issue_and_aligns_by_instant():
    start = pd.Timestamp("2026-12-02T00:00:00+03:00")
    index = pd.date_range(start - 3 * lab.HOUR, periods=48, freq="h").tz_convert("UTC")
    entry = dict.fromkeys(
        ["pv_p10_used", "pv_p50_used", "pv_p90_used", "load_p50_used", "reserve_kwh_by_hour"],
        list(range(48)),
    )
    entry.update(issue_utc=index[0].isoformat(), starts_utc=index.astype(str).tolist())
    future = {"issue_utc": start.isoformat()}
    assert lab.select_forecast([future], start) is None
    times, fc, issued = lab.select_forecast([future, entry], start)
    assert issued == entry["issue_utc"] and times[0] == start
    assert fc["pv_p50_used"] == list(range(3, 48))


def test_overlapping_outages_do_not_double_count():
    start = pd.Timestamp("2026-12-02T00:00:00Z")
    parts = list(
        lab.split_hour(
            start,
            [
                (start - lab.HOUR, start + lab.HOUR / 2),
                (start + lab.HOUR / 4, start + lab.HOUR * 0.75),
            ],
        )
    )
    assert sum(dt for _, dt, _ in parts) == 1
    assert sum(dt for _, dt, up in parts if not up) == 0.75


def test_grid_charging_stops_at_target_and_uses_solar_first():
    battery = lab.Battery(10, 0.1, 1, 5, 5, 0.9, 0.9, export_limit_kw=0)
    assert lab.dispatch(battery, 0.5, 0.59, True, 0.5, 1).battery_kw == pytest.approx(-2)
    assert lab.dispatch(battery, 0.5, 0.59, True, 0.5, 4).battery_kw == -4
    assert lab.dispatch(battery, 0.6, 0.59, True, 1, 0).battery_kw is None
    assert lab.dispatch(battery, 0.5, 0.59, False, 1, 0).battery_kw is None
