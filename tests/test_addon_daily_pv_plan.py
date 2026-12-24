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
        _entry(today - pd.Timedelta(hours=23), 5.0),  # issued at 01:00 yesterday: too late
    ]
    (tmp_path / "forecast_log.jsonl").write_text("\n".join(json.dumps(e) for e in log) + "\n")
    return today


def test_each_day_shows_the_solar_forecast_from_the_evening_before(site):
    rows = {r["date"]: r for r in daily.daily_stats(14)}
    yesterday = (site - pd.Timedelta(days=1)).date().isoformat()
    first = (site - pd.Timedelta(days=2)).date().isoformat()
    assert rows[yesterday]["pv_plan_kwh"] == 48.0  # 24 h x 2 kW, not the 01:00 run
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


@pytest.mark.parametrize("previous", [True, False])
def test_missing_weather_does_not_replace_a_solar_forecast_or_score_as_zero(site, tmp_path, previous):
    _measured(tmp_path)
    start = site - pd.Timedelta(days=1)
    entries = [_entry(start - pd.Timedelta(hours=2), 1.0)] if previous else []
    entries.append(dict(_entry(start, 0.0), pv_available=False))
    (tmp_path / "forecast_log.jsonl").write_text("".join(json.dumps(e) + "\n" for e in entries))
    row = daily.daily_stats(14, now=site)[-1]
    assert row["load_score"]["hours"] == 24
    assert row["pv_plan_issued"] == ("22:00" if previous else None)
    if previous:
        assert row["pv_score"]["total_error_kwh"] == 0
    else:
        assert row["pv_score"] is None and row["pv_plan_kwh"] is None
        assert charts._forecast(entries, start) is None


@pytest.mark.parametrize(("gap", "partial"), [(2, False), (12, True), (7, True)])
def test_daylight_gaps_affect_both_measurements_and_solcast(tmp_path, monkeypatch, gap, partial):
    day = _winter_day(tmp_path, monkeypatch, {"2026-12-20 23:00": 1.0})
    hour = (day + pd.Timedelta(hours=gap)).tz_convert("UTC")
    path = tmp_path / "hourly_audit.jsonl"
    rows = [r for r in path.read_text().splitlines() if pd.Timestamp(json.loads(r)["start_utc"]) != hour]
    path.write_text("\n".join(rows) + "\n")
    path = tmp_path / "forecast_log.jsonl"
    entry = json.loads(path.read_text())
    entry["solcast"] = entry["pv"].copy()
    for key in ("p10", "p50", "p90"):
        entry["solcast"][key] = list(entry["pv"][key])
        entry["solcast"][key][entry["starts_utc"].index(hour.isoformat())] = None
    path.write_text(json.dumps(entry) + "\n")
    later = day + pd.Timedelta(hours=32)
    history = daily.daily_stats(14, now=later)[-1]
    chart = charts.day_charts(None, now=later, day=-1, live=False)["days"][0]
    assert history["pv_solcast_kwh"] == (None if partial else 8.0)
    assert history["pv_partial"] is partial
    assert chart["pv_partial"] is partial
    assert history["pv_score"]["total_error_kwh"] == 0.0


def test_limited_outage_hours_also_count_towards_loss(site, tmp_path, monkeypatch):
    _measured(tmp_path, pv_filter="grid_quality", possible_pv_curtailment=lambda i: i in (34, 35))
    monkeypatch.setattr(daily, "try_load", lambda path: object())
    monkeypatch.setattr(daily, "_potential_pv", lambda bundle, hours: pd.Series([2.0, float("nan")], index=hours))
    row = daily.daily_stats(14, now=site)[-1]
    assert row["pv_curtailed_hours"] == row["pv_limited_hours"] == 2
    assert row["pv_curtailment_loss_kwh"] is None
    monkeypatch.setattr(daily, "_potential_pv", lambda bundle, hours: pd.Series(2.0, index=hours))
    assert daily.daily_stats(14, now=site)[-1]["pv_curtailment_loss_kwh"] == 2.0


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


def _measured(tmp_path, **changes):
    """Rewrite every audit row with the columns the accuracy score needs."""
    path = tmp_path / "hourly_audit.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    for i, row in enumerate(rows):
        row.update(load_filter="keep", solar_elevation_deg=30.0)
        row.update({k: v(i) if callable(v) else v for k, v in changes.items()})
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")


def test_the_evening_forecast_names_the_time_it_was_made(site):
    rows = {r["date"]: r for r in daily.daily_stats(14)}
    yesterday = (site - pd.Timedelta(days=1)).date().isoformat()
    first = (site - pd.Timedelta(days=2)).date().isoformat()
    assert rows[yesterday]["pv_plan_issued"] == "20:00"
    assert rows[first]["pv_plan_issued"] is None  # its forecast was made during the day


def test_an_older_run_names_its_date_too(site):
    day = site - pd.Timedelta(days=1)
    log = [_entry(day - pd.Timedelta(hours=24), 2.0)]
    issued = (day - pd.Timedelta(hours=24)).strftime("%d.%m %H:%M")
    assert charts.day_forecast(log, day, pd.Series(dtype=float))["issued"] == issued


def test_the_midnight_run_is_the_forecast_of_the_day_it_starts(site, tmp_path):
    """Runs log their hour: one made at 00:xx sees the whole day, one made an
    hour later no longer does."""
    _measured(tmp_path)
    day = site - pd.Timedelta(days=1)
    log = [_entry(day - pd.Timedelta(hours=1), 2.0), _entry(day, 3.0), _entry(day + pd.Timedelta(hours=1), 9.0)]
    (tmp_path / "forecast_log.jsonl").write_text("\n".join(json.dumps(e) for e in log) + "\n")
    row = next(r for r in daily.daily_stats(14) if r["date"] == day.date().isoformat())
    assert (row["pv_plan_kwh"], row["pv_plan_from"], row["pv_plan_issued"]) == (72.0, None, "00:00")
    assert row["pv_score"]["total_error_kwh"] == 48.0


def test_a_midnight_first_run_opens_its_own_day(site):
    entries = [_entry(site - pd.Timedelta(days=2), 2.0)]
    assert charts._min_day(entries, site, charts.ZoneInfo("UTC"), {}) == -2
    entries = [_entry(site - pd.Timedelta(days=2, hours=-1), 2.0)]
    assert charts._min_day(entries, site, charts.ZoneInfo("UTC"), {}) == -1


def test_accuracy_scores_the_evening_forecast_under_the_day_it_is_about(site, tmp_path):
    _measured(tmp_path)
    rows = {r["date"]: r for r in daily.daily_stats(14)}
    score = rows[(site - pd.Timedelta(days=1)).date().isoformat()]
    # 24 h x (2 kW - 1 kW): the evening run, not the 01:00 one.
    assert score["pv_score"]["total_error_kwh"] == 24.0
    assert score["pv_score"]["hours"] == 24
    assert score["pv_score"]["coverage_pct"] == 100.0  # P10 1.0 <= 1.0 <= P90
    assert score["load_score"]["total_error_kwh"] == 0.0


@pytest.mark.parametrize("full_band", [False, True])
def test_load_accuracy_never_mixes_corrected_median_with_raw_bounds(site, tmp_path, full_band):
    _measured(tmp_path, load_kw=0.8)
    entry = _entry(site - pd.Timedelta(hours=28), 2.0)
    entry["load_p50_used"] = [0.8] * 48
    if full_band:
        entry.update(load_p10_used=[0.7] * 48, load_p90_used=[0.9] * 48)
    (tmp_path / "forecast_log.jsonl").write_text(json.dumps(entry) + "\n")
    rows = {r["date"]: r for r in daily.daily_stats(14)}
    score = rows[(site - pd.Timedelta(days=1)).date().isoformat()]["load_score"]
    assert score["total_error_kwh"] == 0.0
    assert score["coverage_pct"] == (100.0 if full_band else None)


def test_accuracy_leaves_out_throttled_hours(site, tmp_path):
    _measured(tmp_path, pv_filter=lambda i: "possible_curtailment" if i >= 40 else "keep")
    rows = {r["date"]: r for r in daily.daily_stats(14)}
    score = rows[(site - pd.Timedelta(days=1)).date().isoformat()]["pv_score"]
    assert score["hours"] == 16 and score["total_error_kwh"] == 16.0


def test_accuracy_needs_an_evening_forecast_and_a_finished_day(site, tmp_path):
    _measured(tmp_path)
    first = (site - pd.Timedelta(days=2)).date().isoformat()
    row = next(r for r in daily.daily_stats(14) if r["date"] == first)
    assert row["pv_score"] is None and row["load_score"] is None  # made during the day
    running = daily.daily_stats(14, now=site - pd.Timedelta(minutes=1))[-1]
    assert running["today"] and running["pv_score"] is None and running["load_score"] is None


KYIV = {"latitude": 50.45, "longitude": 30.52, "time_zone": "Europe/Kyiv"}


@pytest.mark.parametrize(
    ("date", "hour"),
    [("2026-06-21", 4), ("2026-12-21", 7), ("2026-03-29", 6),
     ("2026-01-01", 7), ("2026-07-12", 4)],  # 07:58 and 04:59, just before the hour
)
def test_the_cutoff_is_the_hour_the_sun_rises_in(date, hour):
    start = pd.Timestamp(date, tz="Europe/Kyiv")
    assert charts.sun_cutoff(start, KYIV) == start.replace(hour=hour)


@pytest.mark.parametrize(
    ("zone", "date", "lat", "lon", "hour_utc"),
    [
        ("Asia/Tokyo", "2026-01-01", 35.67, 139.7, "2025-12-31 21:00"),
        ("America/New_York", "2026-01-01", 40.71, -74, "2026-01-01 12:00"),
        ("Asia/Kolkata", "2026-01-01", 28.61, 77.21, "2026-01-01 01:00"),
        ("Europe/Oslo", "2026-05-17", 69.65, 18.96, "2026-05-16 22:00"),
    ],
)
def test_sunrise_uses_the_local_date_and_the_utc_forecast_grid(zone, date, lat, lon, hour_utc):
    cutoff = charts.sun_cutoff(pd.Timestamp(date, tz=zone), {"latitude": lat, "longitude": lon})
    assert cutoff == pd.Timestamp(hour_utc, tz="UTC")


def test_the_cutoff_without_a_sunrise_or_a_location_is_midnight():
    winter, summer = (pd.Timestamp(d, tz="Europe/Oslo") for d in ("2026-12-21", "2026-06-21"))
    north = {"latitude": 69.65, "longitude": 18.96}
    for start, opts in ((winter, north), (summer, north), (winter, {})):
        assert charts.sun_cutoff(start, opts) == charts.day_cutoff(start)


def _winter_day(tmp_path, monkeypatch, issues):
    """21 December in Kyiv, sunrise 07:56; ``issues`` maps a local time to kW."""
    monkeypatch.setattr(daily, "DATA", tmp_path)
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    (tmp_path / "options.json").write_text(json.dumps(KYIV))
    day = pd.Timestamp("2026-12-21", tz="Europe/Kyiv")
    rows = [
        {
            "start_utc": h.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "load_kw": 0.5,
            "pv_measured_kw": 1.0 if 8 <= h.tz_convert(day.tz).hour < 16 else 0.0,
            "battery_power_kw_raw_sign": 0.0,
            "grid_power_kw_raw_sign": 0.0,
            "soc_mean": 0.5,
            "pv_filter": "keep",
            "load_filter": "keep",
            "solar_elevation_deg": 30.0 if 8 <= h.tz_convert(day.tz).hour < 16 else -5.0,
            "raw_grid_status": "ok",
        }
        for h in charts.day_hours(day)
    ]
    (tmp_path / "hourly_audit.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    log = []
    for at, kw in issues.items():
        entry = _entry(pd.Timestamp(at, tz=day.tz).tz_convert("UTC"), kw)
        sunny = [8 <= pd.Timestamp(s).tz_convert(day.tz).hour < 16 for s in entry["starts_utc"]]
        for q in ("p10", "p50", "p90"):
            entry["pv"][q] = [v if up else 0.0 for v, up in zip(entry["pv"][q], sunny, strict=True)]
        entry["load"]["p50"] = [kw] * 48
        log.append(entry)
    (tmp_path / "forecast_log.jsonl").write_text("\n".join(json.dumps(e) for e in log) + "\n")
    return day


def test_the_last_run_before_sunrise_is_the_forecast_everywhere(tmp_path, monkeypatch):
    day = _winter_day(tmp_path, monkeypatch, {
        "2026-12-20 23:00": 1.5, "2026-12-21 06:00": 2.0, "2026-12-21 08:00": 9.0, "2026-12-21 12:00": 9.0})
    later = day + pd.Timedelta(hours=34)
    row = next(r for r in daily.daily_stats(14, now=later) if r["date"] == "2026-12-21")
    assert (row["pv_plan_kwh"], row["pv_plan_issued"], row["pv_plan_from"]) == (16.0, "06:00", None)
    assert row["pv_score"]["total_error_kwh"] == 8.0 and row["pv_score"]["hours"] == 8
    # Part of the night's consumption is known by 06:00: it is judged by the midnight forecast.
    assert row["load_score"]["total_error_kwh"] == 24.0  # 24 h x (1.5 - 0.5)
    running = charts.day_charts(None, now=day + pd.Timedelta(hours=15), live=False)["days"][0]
    past = charts.day_charts(None, now=later, live=False, day=-1)["days"][0]
    for chart in (running, past):
        assert (chart["forecast_kwh"], chart["forecast_issued"]) == (16.0, "06:00")
        assert chart["hours"][10]["day_forecast"]["p50"] == 2.0
    assert past["hours"][10]["forecast"]["p50"] == 2.0
    assert past["hours"][10]["load_forecast_kw"] == 1.5


def test_before_sunrise_the_forecast_still_follows_the_runs(tmp_path, monkeypatch):
    day = _winter_day(tmp_path, monkeypatch, {"2026-12-20 23:00": 1.5, "2026-12-21 02:00": 2.5})
    today = charts.day_charts(None, now=day + pd.Timedelta(hours=3), live=False)["days"][0]
    assert (today["forecast_kwh"], today["forecast_issued"]) == (20.0, "02:00")


def test_a_first_night_run_needs_no_run_from_the_evening(tmp_path, monkeypatch):
    # Installed at 05:00: the dark hours before it need no forecast.
    day = _winter_day(tmp_path, monkeypatch, {"2026-12-21 05:00": 2.0, "2026-12-21 09:00": 9.0})
    row = daily.daily_stats(14, now=day + pd.Timedelta(hours=34))[-1]
    assert (row["pv_plan_kwh"], row["pv_plan_issued"], row["pv_plan_from"]) == (16.0, "05:00", None)
    assert row["pv_score"]["total_error_kwh"] == 8.0
    assert row["load_score"] is None  # nothing was forecast by midnight
    assert charts.day_charts(None, now=day + pd.Timedelta(hours=34), live=False)["min_day"] == -1


def test_the_table_and_the_chart_count_the_same_limited_hours(site, tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    _measured(tmp_path, pv_filter=lambda i: "possible_curtailment" if i in (34, 35, 36) else "keep")
    now = site + pd.Timedelta(hours=10)
    rows = {r["date"]: r["pv_limited_hours"] for r in daily.daily_stats(14, now=now)}
    yesterday = (site - pd.Timedelta(days=1)).date().isoformat()
    first = (site - pd.Timedelta(days=2)).date().isoformat()
    assert (rows[first], rows[yesterday]) == (0, 3)
    chart = charts.day_charts(None, now=now, live=False, day=-1)["days"][0]
    assert sum(h["throttled"] for h in chart["hours"]) == 3


def test_daily_uses_both_measured_grid_directions_before_hourly_net(site, tmp_path):
    path = tmp_path / "hourly_audit.jsonl"
    row = json.loads(path.read_text().splitlines()[0])
    row.update(grid_power_kw_raw_sign=0.5, flow_grid_s=3600, flow_import=2, flow_export=1.5)
    path.write_text(json.dumps(row))
    day, = daily.daily_stats(None, now=site + pd.Timedelta(days=1))
    assert day["grid_import_kwh"] == 2
    assert day["grid_export_kwh"] == 1.5
    assert not day["grid_estimated"]
