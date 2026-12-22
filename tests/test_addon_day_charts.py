"""Data behind the panel's today/tomorrow charts: forecast, actual, SOC."""

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import charts  # noqa: E402
import learning  # noqa: E402
import pipeline  # noqa: E402

NOW = datetime(2026, 11, 21, 12, 30, tzinfo=UTC)  # 12:30 local (UTC site)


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
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    (tmp_path / "options.json").write_text(json.dumps({"time_zone": "UTC"}))
    hours = pd.date_range("2026-11-21 00:00", "2026-11-21 11:00", freq="h", tz="UTC")
    rows = [
        {
            "start_utc": h.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "pv_measured_kw": 2.0 if h.hour == 11 else 1.0,
            "soc_mean": 0.5,
            "pv_filter": "possible_curtailment" if h.hour == 11 else "keep",
        }
        for h in hours
    ]
    (tmp_path / "hourly_audit.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    log = [
        _entry(pd.Timestamp("2026-11-20 20:00", tz="UTC"), 2.0),
        _entry(pd.Timestamp("2026-11-21 01:00", tz="UTC"), 1.0),
        _entry(pd.Timestamp("2026-11-21 10:00", tz="UTC"), 3.0),
    ]
    (tmp_path / "forecast_log.jsonl").write_text("\n".join(json.dumps(e) for e in log) + "\n")
    report = {
        "issue_utc": "2026-11-21T12:00:00+00:00",
        "advisory": {"optimizer": {"soc_opt": [0.6, 0.7] + [0.8] * 46}},
    }
    return report


def test_throttling_respects_daylight_and_the_recorded_charge_limit():
    night = {"solar_elevation_deg": -25, "soc_mean": 0.98, "export_kwh": 0, "grid_quality": "ok"}
    saturated = {
        "solar_elevation_deg": 35, "soc_mean": 0.55, "export_kwh": 0,
        "battery_power_kw_raw_sign": -5, "pv_measured_kw": 5, "grid_quality": "recorded_outage",
    }
    for row in (night, saturated):
        pipeline.apply_quality_filters(row, max_charge_kw=5)
    assert saturated["pv_filter"] == "grid_quality"
    legacy = {"soc_mean": 0.98, "export_kwh": 0, "pv_filter": "keep"}
    audit = pd.DataFrame([
        night, saturated, legacy, dict(legacy, solar_elevation_deg=10), dict(legacy, solar_elevation_deg=35),
    ])
    assert charts.throttled_hours(audit).tolist() == [False, True, False, False, True]


def test_today_shows_the_forecast_in_effect_and_the_measurements(site):
    data = charts.day_charts(site, now=NOW, live=False)
    assert len(data["days"]) == 1
    today = data["days"][0]
    tomorrow = charts.day_charts(site, now=NOW, live=False, day=1)["days"][0]
    assert (today["label"], tomorrow["label"]) == ("Сегодня", "Завтра")
    hours = today["hours"]
    assert len(hours) == 24 and hours[12]["current"] and hours[11]["past"]
    # 09:00 used the 01:00 run; 11:00 and later the 10:00 run.
    assert hours[9]["forecast"]["p50"] == 1.0
    assert hours[11]["forecast"] == {"p10": 1.5, "p50": 3.0, "p90": 4.5}
    assert hours[9]["actual_kw"] == 1.0 and not hours[9]["throttled"]
    assert hours[11]["throttled"]  # a full battery throttled the panels
    assert hours[13]["actual_kw"] is None
    # SOC: measured before now; planned wherever a plan covered the hour
    # (no archived plans here, so past hours have none yet).
    assert hours[10]["soc_pct"] == 50.0 and hours[10]["soc_plan_pct"] is None
    assert hours[12]["soc_plan_pct"] == 60.0 and hours[13]["soc_plan_pct"] == 65.0
    assert today["actual_kwh"] == 13.0  # 11 h x 1 kW + 2 kW


def test_the_day_keeps_one_forecast_whatever_later_runs_say(site, tmp_path):
    """The last run by 00:00 is what the app forecast for the day: the runs of
    01:00 and 10:00 change the plan, not that figure."""
    today = charts.day_charts(site, now=NOW, live=False)["days"][0]
    assert today["forecast_kwh"] == 48.0 and today["forecast_from"] is None  # 24 h x 2 kW
    assert {h["day_forecast"]["p50"] for h in today["hours"]} == {2.0}
    assert today["forecast_issued"] == "20:00"
    # The next day the chart and the history table still show the same figure.
    later = NOW + timedelta(days=1)
    past = charts.day_charts(None, now=later, live=False, day=-1)["days"][0]
    assert past["forecast_kwh"] == 48.0


def test_without_an_evening_run_the_first_run_of_the_day_is_the_forecast(site, tmp_path):
    # A fresh install at 10:00: what was measured before it plus its forecast.
    log = learning.read_forecast_log(tmp_path / "forecast_log.jsonl")[2:]
    log.append(_entry(pd.Timestamp("2026-11-21 12:00", tz="UTC"), 9.0))
    (tmp_path / "forecast_log.jsonl").write_text("\n".join(json.dumps(e) for e in log) + "\n")
    today = charts.day_charts(site, now=NOW, live=False)["days"][0]
    assert today["forecast_kwh"] == 52.0  # 10 h x 1 kW measured + 14 h x 3 kW
    assert today["forecast_from"] == "10:00"
    assert today["hours"][9]["day_forecast"] is None
    assert today["hours"][10]["day_forecast"]["p50"] == 3.0


def test_a_first_run_after_unmeasured_hours_gives_no_day_figure(site, tmp_path):
    log = learning.read_forecast_log(tmp_path / "forecast_log.jsonl")[2:]
    (tmp_path / "forecast_log.jsonl").write_text("\n".join(json.dumps(e) for e in log) + "\n")
    (tmp_path / "hourly_audit.jsonl").write_text(
        "\n".join((tmp_path / "hourly_audit.jsonl").read_text().splitlines()[6:]) + "\n"
    )
    assert charts.day_charts(site, now=NOW, live=False)["days"][0]["forecast_kwh"] is None


def test_an_evening_run_that_ends_before_the_day_does_is_not_its_forecast(site, tmp_path):
    # The add-on was off for a day: that run covers today only until 08:00.
    log = [_entry(pd.Timestamp("2026-11-19 08:00", tz="UTC"), 2.0),
           _entry(pd.Timestamp("2026-11-21 10:00", tz="UTC"), 3.0)]
    (tmp_path / "forecast_log.jsonl").write_text("\n".join(json.dumps(e) for e in log) + "\n")
    today = charts.day_charts(site, now=NOW, live=False)["days"][0]
    assert (today["forecast_kwh"], today["forecast_from"]) == (52.0, "10:00")


def test_tomorrow_is_forecast_and_plan_only(site):
    tomorrow = charts.day_charts(site, now=NOW, live=False, day=1)["days"][0]
    assert all(h["actual_kw"] is None for h in tomorrow["hours"])
    assert tomorrow["hours"][0]["forecast"]["p50"] == 3.0
    assert tomorrow["hours"][0]["soc_plan_pct"] == 80.0
    assert tomorrow["forecast_kwh"] == pytest.approx(3.0 * 24)


def test_consumption_is_aligned_with_solar_without_fabricating_measurements(site, tmp_path):
    path = tmp_path / "hourly_audit.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[9]["load_kw"] = 1.7
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
    days = [charts.day_charts(site, now=NOW, live=False, day=d)["days"][0] for d in (0, 1)]
    assert days[0]["hours"][9]["load_actual_kw"] == 1.7
    assert days[0]["hours"][8]["load_actual_kw"] is None
    assert days[0]["hours"][9]["load_forecast_kw"] == 0.5
    assert days[1]["hours"][0]["load_forecast_kw"] == 0.5
    assert all(h["load_actual_kw"] is None for h in days[1]["hours"])


def test_without_a_plan_the_chart_says_so(site):
    data = charts.day_charts(None, now=NOW, live=False)
    assert data["plan_note"] and all(
        h["soc_plan_pct"] is None for day in data["days"] for h in day["hours"]
    )


def test_compact_history_gives_identical_chart_data(site, tmp_path):
    before = charts.day_charts(site, now=NOW, live=False)
    charts.data_store.compact_data(tmp_path)
    assert charts.day_charts(site, now=NOW, live=False) == before


def test_past_hours_show_the_plan_that_covered_them(site, tmp_path):
    # Yesterday's evening plan covered today's early hours: the chart must
    # show it next to the measured SOC instead of hiding it in the past.
    archive = tmp_path / "shadow_reports"
    archive.mkdir()
    (archive / "2026-11-20.json").write_text(
        json.dumps(
            {
                "issue_utc": "2026-11-20T20:00:00+00:00",
                "advisory": {"optimizer": {"soc_opt": [0.4] * 48}},
            }
        )
    )
    hours = charts.day_charts(site, now=NOW, live=False)["days"][0]["hours"]
    assert hours[5]["soc_plan_pct"] == 40.0  # from the archived plan
    assert hours[10]["soc_pct"] == 50.0 and hours[10]["soc_plan_pct"] == 40.0
    # Since the live report's issue (12:00) its own plan wins again.
    assert hours[12]["soc_plan_pct"] == 60.0
    # A duplicated archive of the live report changes nothing.
    (archive / "2026-11-21.json").write_text(json.dumps(site))
    assert charts.day_charts(site, now=NOW, live=False)["days"][0]["hours"][12][
        "soc_plan_pct"
    ] == 60.0


@pytest.fixture
def site_tariff(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    (tmp_path / "options.json").write_text(
        json.dumps(
            {
                "time_zone": "UTC",
                "tariff_enabled": True,
                "tariff_cheap_windows": "23:00-07:00",
            }
        )
    )
    hours = pd.date_range("2026-11-21 00:00", "2026-11-21 11:00", freq="h", tz="UTC")
    rows = [
        {
            "start_utc": h.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "pv_measured_kw": 1.0,
            "soc_mean": 0.5,
            "grid_power_kw_raw_sign": 0.8,
            "raw_grid_status": "outage" if h.hour == 3 else "ok",
            "grid_quality": "recorded_outage" if h.hour == 3 else "ok",
        }
        for h in hours
    ]
    (tmp_path / "hourly_audit.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return {
        "issue_utc": "2026-11-21T12:00:00+00:00",
        "advisory": {
            "floor_profile": [
                {"start_local": "12:00", "floor_soc": 0.35}
            ] * 24,
            "optimizer": {"soc_opt": [0.6] * 48, "p_grid_kw": [1.5] * 48},
        },
    }


def test_tariff_outage_and_plan_layers_reach_the_hours(site_tariff):
    today = charts.day_charts(site_tariff, now=NOW, live=False)["days"][0]
    tomorrow = charts.day_charts(site_tariff, now=NOW, live=False, day=1)["days"][0]
    hours = today["hours"]
    # Cheap window 23:00-07:00 wraps midnight: early hours cheap, noon not.
    assert hours[2]["cheap"] and hours[6]["cheap"]
    assert not hours[12]["cheap"]
    assert tomorrow["hours"][2]["cheap"]  # the window repeats every day
    # The outage hour is flagged from the audit's grid status.
    assert hours[3]["outage"] and not hours[4]["outage"]
    # Floor and grid plans stitched from the report cover plan hours.
    assert hours[12]["floor_plan_pct"] == 35.0 and hours[12]["grid_plan_kw"] == 1.5
    assert tomorrow["hours"][0]["floor_plan_pct"] == 35.0
    # Measured grid import reaches the past hours.
    assert hours[3]["grid_actual_kw"] == 0.8
    assert hours[12]["grid_actual_kw"] is None  # future


LATE = NOW + timedelta(days=1)  # 2026-11-21 is then yesterday


def _archive(tmp_path, date, issue, soc):
    archive = tmp_path / "shadow_reports"
    archive.mkdir(exist_ok=True)
    report = {"issue_utc": issue, "advisory": {"optimizer": {"soc_opt": [soc] * 48}}}
    (archive / f"{date}.json").write_text(json.dumps(report))


def test_past_day_uses_the_forecast_issued_before_its_midnight(site):
    day = charts.day_charts(site, now=LATE, live=False, day=-1)["days"][0]
    assert (day["label"], day["label_en"], day["date_iso"]) == ("Вчера", "Yesterday", "2026-11-21")
    assert all(h["past"] and not h["current"] for h in day["hours"])
    # The 20:00 run of the evening before, not the 01:00 or 10:00 runs.
    assert {h["forecast"]["p50"] for h in day["hours"]} == {2.0}
    assert {h["load_forecast_kw"] for h in day["hours"]} == {0.5}
    assert day["hours"][9]["actual_kw"] == 1.0
    assert day["forecast_kwh"] == pytest.approx(2.0 * 24)
    assert day["actual_kwh"] == 13.0


def test_past_day_plan_comes_from_the_evening_before(site, tmp_path):
    _archive(tmp_path, "2026-11-20", "2026-11-20T21:00:00+00:00", 0.4)
    _archive(tmp_path, "2026-11-21", "2026-11-21T22:00:00+00:00", 0.9)
    data = charts.day_charts(site, now=LATE, live=False, day=-1)
    assert {h["soc_plan_pct"] for h in data["days"][0]["hours"]} == {40.0}
    assert data["plan_note"] is None


def test_past_day_without_evening_report_says_so(site, tmp_path):
    _archive(tmp_path, "2026-11-21", "2026-11-21T22:00:00+00:00", 0.9)
    data = charts.day_charts(site, now=LATE, live=False, day=-1)
    assert all(h["soc_plan_pct"] is None for h in data["days"][0]["hours"])
    assert data["plan_note"] and data["plan_note_en"]


def test_day_offset_is_clamped(site):
    # The oldest forecast was issued 2026-11-20: 2026-11-21 is the first
    # day with a forecast from the evening before.
    assert charts.day_charts(site, now=NOW, live=False)["min_day"] == 0
    assert charts.day_charts(site, now=LATE, live=False, day=-999)["day"] == -1
    assert charts.day_charts(site, now=LATE, live=False, day=5)["day"] == 1
    data = charts.day_charts(site, now=LATE, live=False)
    assert (data["day"], data["min_day"], data["max_day"]) == (0, -1, 1)


def test_empty_log_allows_only_today_and_tomorrow(site, tmp_path):
    (tmp_path / "forecast_log.jsonl").write_text("")
    data = charts.day_charts(site, now=LATE, live=False, day=-1)
    assert (data["day"], data["min_day"]) == (0, 0)


def test_past_day_across_dst_keeps_local_midnights(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    (tmp_path / "options.json").write_text(json.dumps({"time_zone": "Europe/Berlin"}))
    entry = _entry(pd.Timestamp("2026-10-24 18:00", tz="UTC"), 1.0)  # 20:00 local
    (tmp_path / "forecast_log.jsonl").write_text(json.dumps(entry) + "\n")
    now = datetime(2026, 10, 27, 10, 0, tzinfo=UTC)
    data = charts.day_charts(None, now=now, live=False, day=-2)
    day = data["days"][0]
    assert (data["day"], day["date_iso"]) == (-2, "2026-10-25")  # clocks go back
    assert len(day["hours"]) == 25
    assert day["hours"][0]["label"] == "00" and day["hours"][-1]["label"] == "23"
    assert day["hours"][0]["start_utc"] == "2026-10-24T22:00:00+00:00"


@pytest.mark.parametrize(("query", "expected"), [("?day=-3", -3), ("?day=abc", 0), ("", 0)])
def test_api_passes_the_day_offset(monkeypatch, query, expected):
    import threading
    import urllib.request
    from http.server import ThreadingHTTPServer

    import main

    seen = []
    monkeypatch.setattr(main, "latest_report", lambda: None)
    monkeypatch.setattr(
        main.charts, "day_charts", lambda report, day=0: seen.append(day) or {"days": []}
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), main.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/api/day_charts{query}"
        with urllib.request.urlopen(url, timeout=10) as response:
            assert response.status == 200
    finally:
        server.shutdown()
        server.server_close()
    assert seen == [expected]


def test_half_hour_zone_uses_the_utc_hours_of_its_local_day(tmp_path, monkeypatch):
    # Kolkata is UTC+5:30: its midnight falls at 18:30 UTC, between the whole
    # UTC hours that forecasts and measurements are kept on.
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    (tmp_path / "options.json").write_text(json.dumps({"time_zone": "Asia/Kolkata"}))
    hours = pd.date_range("2026-11-19 19:00", "2026-11-21 08:00", freq="h", tz="UTC")
    rows = [{"start_utc": h.strftime("%Y-%m-%dT%H:%M:%S.000Z"), "pv_measured_kw": 1.0} for h in hours]
    (tmp_path / "hourly_audit.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    log = [_entry(pd.Timestamp("2026-11-19 12:00", tz="UTC"), 2.0)]
    (tmp_path / "forecast_log.jsonl").write_text(json.dumps(log[0]) + "\n")
    now = datetime(2026, 11, 21, 8, 30, tzinfo=UTC)  # 14:00 local
    today = charts.day_charts(None, now=now, live=False)["days"][0]["hours"]
    assert len(today) == 24
    assert today[0]["start_utc"] == "2026-11-20T19:00:00+00:00" and today[0]["label"] == "00"
    assert today[-1]["start_utc"] == "2026-11-21T18:00:00+00:00"
    assert today[5]["forecast"]["p50"] == 2.0 and today[5]["actual_kw"] == 1.0
    past = charts.day_charts(None, now=now, live=False, day=-1)["days"][0]
    assert past["forecast_kwh"] == pytest.approx(48.0) and past["actual_kwh"] == 24.0


def test_solcast_shows_next_to_our_forecast_when_logged(site, tmp_path):
    # Solcast rides in its own block of the log entry; runs without it (and
    # hours it does not cover) leave the line empty, our forecast unchanged.
    log = learning.read_forecast_log(tmp_path / "forecast_log.jsonl")
    log[-1]["solcast"] = {"p10": [0.6] * 47 + [None], "p50": [1.2] * 47 + [None], "p90": [2.4] * 47 + [None]}
    (tmp_path / "forecast_log.jsonl").write_text("\n".join(json.dumps(e) for e in log) + "\n")
    hours = charts.day_charts(site, now=NOW, live=False)["days"][0]["hours"]
    assert hours[11]["solcast_kw"] == 1.2 and hours[11]["forecast"]["p50"] == 3.0
    assert hours[9]["solcast_kw"] is None and hours[9]["forecast"]["p50"] == 1.0


def test_no_solcast_anywhere_leaves_the_line_empty(site):
    hours = charts.day_charts(site, now=NOW, live=False)["days"][0]["hours"]
    assert all(h["solcast_kw"] is None for h in hours)


def test_current_hour_shows_energy_produced_so_far_not_the_power_right_now(site, monkeypatch):
    """12:00-12:30 at 1 kW for 20 min then 4 kW for 10 min: 1.0 kWh so far,
    whatever the inverter reads at this moment (4 kW)."""
    entity = "sensor.pv"
    monkeypatch.setattr(pipeline, "_role_pairs", lambda ent, field: [(entity, 1.0)])
    monkeypatch.setattr(pipeline, "ha_get", lambda path, timeout=10, fresh=False: {"state": "4.0"})
    monkeypatch.setattr(
        pipeline,
        "fetch_history",
        lambda start, end, entities: {
            entity: [
                {"state": "1.0", "last_updated": "2026-11-21T11:50:00+00:00"},
                {"state": "4.0", "last_updated": "2026-11-21T12:20:00+00:00"},
            ]
        },
    )
    hour = charts.day_charts(site, now=NOW)["days"][0]["hours"][12]
    assert hour["current"] is True
    assert hour["actual_kw"] == pytest.approx(1.0)
    assert hour["live_kw"] == 4.0


def test_an_unavailable_stretch_of_the_current_hour_produces_nothing(site, monkeypatch):
    """5 kW for 10 minutes, then the sensor offline: the last reading was held
    to the end and added energy that was never produced."""
    monkeypatch.setattr(pipeline, "_role_pairs", lambda ent, field: [("sensor.pv", 1.0), ("2", 1.0)])
    monkeypatch.setattr(pipeline, "ha_get", lambda path, timeout=10, fresh=False: {"state": "unavailable"})
    asked = []

    def history(start, end, entities):
        asked.extend(entities)
        return {
            "sensor.pv": [
                {"state": "6.0", "last_updated": "2026-11-21T12:00:00+00:00"},
                {"state": "unavailable", "last_updated": "2026-11-21T12:10:00+00:00"},
            ]
        }

    monkeypatch.setattr(pipeline, "fetch_history", history)
    hour = charts.day_charts(site, now=NOW)["days"][0]["hours"][12]
    # 6 kW x 10 min = 1.0 kWh, plus the 2 kW given as a number for 30 min.
    assert hour["actual_kw"] == pytest.approx(2.0)
    assert asked == ["sensor.pv"]  # a number in the settings is not asked from HA


def test_produced_counts_the_current_hour_so_far(site, monkeypatch):
    """"Still expected" holds only the rest of the current hour, so what that
    hour has produced so far belongs to "produced", not to neither."""
    monkeypatch.setattr(charts, "_live", lambda opts: (2.0, 50.0))
    monkeypatch.setattr(charts, "_produced_this_hour", lambda opts, now: 0.4)
    today = charts.day_charts(site, now=NOW, live=True)["days"][0]
    assert today["hours"][12]["current"] and today["hours"][12]["actual_kw"] == 0.4
    assert today["actual_kwh"] == 13.4  # 13 kWh of past hours + 0.4 this hour


def test_hours_say_whether_the_audit_observed_them(site):
    hours = charts.day_charts(site, now=NOW, live=False)["days"][0]["hours"]
    assert hours[10]["observed"] and not hours[13]["observed"]


def test_weather_uses_stored_snapshot_only_for_upcoming_hours(site, monkeypatch):
    times = pd.date_range(NOW.replace(minute=0), periods=2, freq="h")
    weather = pd.DataFrame({"temperature_2m": [4, 6], "cloud_cover": [50, 70]}, index=times)
    monkeypatch.setattr(pipeline, "archived_weather", lambda: weather)
    hours = charts.day_charts(site, now=NOW, live=False)["days"][0]["hours"]
    assert hours[11]["weather"] is None
    assert hours[12]["weather"]["temperature_c"] == 5
    assert hours[12]["weather"]["cloud_cover_pct"] == 60


def test_chart_reads_only_completed_hours_missing_since_plan(site, monkeypatch):
    before = pipeline._read_audit()
    calls = []

    def recent(opts, ent, hours):
        calls.append(hours)
        return [
            {"start_utc": h.isoformat(), "load_kw": 0.67, "pv_measured_kw": 1.7, "soc_mean": 0.56}
            for h in hours
        ]

    monkeypatch.setattr(pipeline, "_rows_for_hours", recent)
    monkeypatch.setattr(pipeline, "resolve_entities", lambda opts: {})
    monkeypatch.setattr(charts, "_live", lambda opts: (1.2, 55))
    monkeypatch.setattr(charts, "_produced_this_hour", lambda opts, now: 0.3)
    hours = charts.day_charts(site, now=NOW + timedelta(hours=2))["days"][0]["hours"]
    assert calls == [[NOW.replace(minute=0), NOW.replace(minute=0) + timedelta(hours=1)]]
    assert hours[13]["actual_kw"] == 1.7 and hours[13]["load_actual_kw"] == 0.67
    assert hours[13]["soc_pct"] == 56
    assert hours[14]["actual_kw"] == 0.3 and hours[14]["live_kw"] == 1.2
    pd.testing.assert_frame_equal(pipeline._read_audit(), before)


def test_display_gap_stays_missing_if_recorder_unavailable(site, monkeypatch):
    def unavailable(*args):
        raise TimeoutError

    monkeypatch.setattr(pipeline, "_rows_for_hours", unavailable)
    monkeypatch.setattr(pipeline, "resolve_entities", lambda opts: {})
    audit = pipeline._read_audit()
    assert charts._with_recent_hours(audit, pd.Timestamp(NOW) + pd.Timedelta(hours=1), {}) is audit


def test_chart_keeps_restoration_between_adjacent_outage_hours(site_tariff, monkeypatch):
    from emhass.outage_log import OutageEvent

    def at(h, m):
        return NOW.replace(hour=h, minute=m)

    events = [
        OutageEvent(at(2, 15), at(3, 1), "measured"),
        OutageEvent(at(4, 51), at(4, 53), "measured"),
        OutageEvent(at(4, 55), at(5, 0), "measured"),
    ]
    monkeypatch.setattr(pipeline, "load_outage_events", lambda: events)
    hours = charts.day_charts(site_tariff, now=NOW, live=False)["days"][0]["hours"]
    assert hours[2]["outage_seconds"] == [[900, 3600]]
    assert hours[3]["outage_seconds"] == [[0, 60]]
    assert hours[4]["outage_seconds"] == [[3060, 3180], [3300, 3600]]
    assert not hours[5]["outage"]


def test_live_grid_restoration_overrides_hourly_flag(monkeypatch):
    def state(h, m, value):
        return {"last_changed": NOW.replace(hour=h, minute=m).isoformat(), "state": value}

    states = [
        state(0, 0, "on"), state(10, 15, "off"), state(11, 1, "on"), state(12, 20, "off")
    ]
    monkeypatch.setattr(pipeline, "fetch_history", lambda *args: {"grid": states})
    stamps = pd.date_range(NOW.replace(hour=0, minute=0), periods=24, freq="h")
    spans = charts._outage_seconds(stamps, NOW, "grid")
    assert spans[stamps[9]] == []
    assert spans[stamps[11]] == [[0, 60]]
    assert spans[stamps[12]] == [[1200, 1800]]
    states.append(state(12, 23, "on"))
    assert charts._outage_seconds(stamps, NOW, "grid")[stamps[12]] == [[1200, 1380]]


def test_outage_detail_unavailable_keeps_audit_without_inventing_times(site_tariff, monkeypatch):
    def offline(*args):
        raise OSError("offline")

    monkeypatch.setattr(pipeline, "fetch_history", offline)
    monkeypatch.setattr(pipeline, "load_outage_events", offline)
    assert charts._outage_seconds(pd.date_range(NOW, periods=2, freq="h") - pd.Timedelta(hours=2), NOW, "grid") == {}
    hour = charts.day_charts(site_tariff, now=NOW, live=False)["days"][0]["hours"][3]
    assert hour["outage"] and hour["outage_seconds"] is None


def test_archived_forecast_available_in_chart_and_export(site, tmp_path):
    import io
    import zipfile

    import diagnostics

    later = NOW + timedelta(days=140)
    learning.append_forecast_log(
        tmp_path / "forecast_log.jsonl", _entry(later.replace(minute=0), 3.0), now=later
    )
    data = charts.day_charts(None, now=later, live=False, day=-140)
    assert data["min_day"] == -140
    assert data["days"][0]["forecast_kwh"] == 48.0
    with zipfile.ZipFile(io.BytesIO(diagnostics.archive(tmp_path, None, later))) as z:
        assert "data/forecast_archive/2026-11-20.jsonl.gz" in z.namelist()
