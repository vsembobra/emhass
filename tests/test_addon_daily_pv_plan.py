"""History table: each day's solar forecast from the evening before."""

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import charts  # noqa: E402
import daily  # noqa: E402
import learning  # noqa: E402
import pipeline  # noqa: E402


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
    # Nothing was issued before it: 20 h x 1 kW measured + 4 h x 2 kW of its
    # first run, named as such.
    assert (rows[first]["pv_plan_kwh"], rows[first]["pv_plan_from"]) == (28.0, "20:00")
    assert rows[yesterday]["pv_plan_from"] is None


def test_the_table_and_the_chart_show_the_same_forecast(site, tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    now = site + pd.Timedelta(hours=10)
    rows = {r["date"]: r for r in daily.daily_stats(14, now=now)}
    for back in (1, 2):
        # Seen while the day runs and after it is over: one figure.
        day = site - pd.Timedelta(days=back)
        running = charts.day_charts(None, now=day + pd.Timedelta(hours=22), live=False)["days"][0]
        row = rows[day.date().isoformat()]
        assert row["pv_plan_kwh"] == running["forecast_kwh"]
        assert row["pv_plan_from"] == running["forecast_from"]


def test_the_chart_rounds_a_past_days_production_like_the_table(site, tmp_path, monkeypatch):
    """Rounded apart, the two showed -15 % and -16 % for one day."""
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    path = tmp_path / "hourly_audit.jsonl"
    path.write_text(path.read_text().replace('"pv_measured_kw": 1.0', '"pv_measured_kw": 0.2896'))
    now = site + pd.Timedelta(hours=10)
    row = next(r for r in daily.daily_stats(14, now=now)
               if r["date"] == (site - pd.Timedelta(days=1)).date().isoformat())
    chart = charts.day_charts(None, now=now, live=False, day=-1)["days"][0]
    assert chart["actual_kwh"] == row["pv_measured_kwh"] == 6.95


def test_only_the_running_day_is_marked_today(site):
    # ``site`` is today's local midnight; a minute before it the day is over.
    day = (site - pd.Timedelta(days=1)).date().isoformat()
    rows = daily.daily_stats(14, now=site - pd.Timedelta(minutes=1))
    assert [r["date"] for r in rows if r["today"]] == [day]
    rows = daily.daily_stats(14, now=site + pd.Timedelta(minutes=1))
    assert not next(r for r in rows if r["date"] == day)["today"]


def test_no_forecast_log_leaves_the_plan_empty(site, tmp_path):
    (tmp_path / "forecast_log.jsonl").unlink()
    assert all(r["pv_plan_kwh"] is None for r in daily.daily_stats(14))


def test_history_keeps_its_days_after_a_clock_change(tmp_path, monkeypatch):
    # Clocks went back on 2026-10-25 in Berlin: the 14-day window still
    # starts at a local midnight, so every day keeps its row.
    monkeypatch.setattr(daily, "DATA", tmp_path)
    (tmp_path / "options.json").write_text(json.dumps({"time_zone": "Europe/Berlin"}))
    hours = pd.date_range("2026-10-18 22:00", "2026-11-01 10:00", freq="h", tz="UTC")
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
    now = pd.Timestamp("2026-11-01 12:00", tz="Europe/Berlin")
    dates = [r["date"] for r in daily.daily_stats(14, now=now)]
    assert dates[0] == "2026-10-19" and dates[-1] == "2026-11-01" and len(dates) == 14
    assert next(r for r in daily.daily_stats(14, now=now) if r["date"] == "2026-10-25")["load_kwh"] == 12.5


def test_half_hour_zone_gets_its_evening_plan(tmp_path, monkeypatch):
    monkeypatch.setattr(daily, "DATA", tmp_path)
    (tmp_path / "options.json").write_text(json.dumps({"time_zone": "Asia/Kolkata"}))
    hours = pd.date_range("2026-11-19 19:00", "2026-11-21 08:00", freq="h", tz="UTC")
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
    (tmp_path / "forecast_log.jsonl").write_text(
        json.dumps(_entry(pd.Timestamp("2026-11-19 12:00", tz="UTC"), 2.0)) + "\n"
    )
    now = pd.Timestamp("2026-11-21 14:00", tz="Asia/Kolkata")
    row = next(r for r in daily.daily_stats(14, now=now) if r["date"] == "2026-11-20")
    assert row["pv_plan_kwh"] == 48.0 and row["pv_measured_kwh"] == 24.0


def test_each_day_shows_solcast_from_the_evening_before(site, tmp_path):
    log = learning.read_forecast_log(tmp_path / "forecast_log.jsonl")
    log[0]["solcast"] = {"p10": [1.0] * 48, "p50": [1.5] * 48, "p90": [2.0] * 48}
    (tmp_path / "forecast_log.jsonl").write_text("\n".join(json.dumps(e) for e in log) + "\n")
    rows = {r["date"]: r for r in daily.daily_stats(14)}
    yesterday = (site - pd.Timedelta(days=1)).date().isoformat()
    assert rows[yesterday]["pv_solcast_kwh"] == 36.0 and rows[yesterday]["pv_plan_kwh"] == 48.0
    assert all(r["pv_solcast_kwh"] is None for d, r in rows.items() if d != yesterday)


def test_all_history_separates_direct_import_and_production(site, tmp_path):
    path = tmp_path / "hourly_audit.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()][:4]
    for row, (load, grid, solar) in zip(
        rows, [(1, 8, 0), (3, -1, 6), (2, None, 1), (2, 1, None)], strict=True
    ):
        row.update(load_kw=load, grid_power_kw_raw_sign=grid, pv_measured_kw=solar)
    path.write_text("\n".join(json.dumps(r) for r in rows))
    later = site + pd.Timedelta(days=30)
    assert daily.daily_stats(14, now=later) == []
    day, = daily.daily_stats(None, now=later)
    assert day["grid_import_kwh"] == 9
    assert day["autonomous_kwh"] == 4
    assert day["autonomy_load_kwh"] == 6
    assert day["generation_kwh"] == 7
    assert day["generation_load_kwh"] == 6
    assert day["partial"]


def test_archive_api_is_opt_in(monkeypatch):
    from types import SimpleNamespace

    import main

    calls = []
    monkeypatch.setattr(main.daily, "daily_stats", lambda days: calls.append(days) or [])
    for path in ("/api/daily", "/api/daily?all=1"):
        handler = SimpleNamespace(path=path, _json=lambda code, data: None)
        main.Handler.do_GET(handler)
    assert calls == [14, None]
