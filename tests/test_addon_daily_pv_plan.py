"""History table: each day's solar forecast from the evening before."""

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import daily  # noqa: E402
import learning  # noqa: E402


def _entry(issue, pv):
    starts = pd.date_range(issue, periods=48, freq="h")
    return learning.log_entry(
        issue,
        starts,
        ([0.4] * 48, [0.5] * 48, [0.6] * 48),
        "model",
        ([pv * 0.5] * 48, [pv] * 48, [pv * 1.5] * 48),
        "model",
    )


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setattr(daily, "DATA", tmp_path)
    (tmp_path / "options.json").write_text(json.dumps({"time_zone": "UTC"}))
    today = pd.Timestamp.now(tz="UTC").normalize()
    hours = pd.date_range(today - pd.Timedelta(days=2), today, freq="h", inclusive="left")
    rows = [
        {
            "start_utc": h.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "load_kw": 0.5,
            "pv_measured_kw": 1.0,
            "battery_power_kw_raw_sign": 0.0,
            "grid_power_kw_raw_sign": 0.0,
            "soc_mean": 0.5,
            "pv_filter": "keep",
            "raw_grid_status": "ok",
        }
        for h in hours
    ]
    (tmp_path / "hourly_audit.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    log = [
        _entry(today - pd.Timedelta(hours=28), 2.0),  # the evening before yesterday
        _entry(today - pd.Timedelta(hours=24), 5.0),  # issued at yesterday's midnight
    ]
    (tmp_path / "forecast_log.jsonl").write_text("\n".join(json.dumps(e) for e in log) + "\n")
    return today


def test_each_day_shows_the_solar_forecast_from_the_evening_before(site):
    rows = {r["date"]: r for r in daily.daily_stats(14)}
    yesterday = (site - pd.Timedelta(days=1)).date().isoformat()
    first = (site - pd.Timedelta(days=2)).date().isoformat()
    assert rows[yesterday]["pv_plan_kwh"] == 48.0  # 24 h x 2 kW, not the midnight run
    assert rows[yesterday]["pv_measured_kwh"] == 24.0
    assert rows[first]["pv_plan_kwh"] is None  # nothing was issued before it


def test_no_forecast_log_leaves_the_plan_empty(site, tmp_path):
    (tmp_path / "forecast_log.jsonl").unlink()
    assert all(r["pv_plan_kwh"] is None for r in daily.daily_stats(14))
