"""Repeated panel and plan reads must see the current files, with isolated working copies."""

import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd

ADDON = Path(__file__).resolve().parents[1] / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import data_store  # noqa: E402
import learning  # noqa: E402
import pipeline  # noqa: E402
import retrain  # noqa: E402

from emhass import pv_quantiles as pv  # noqa: E402


def test_shared_audit_and_migration(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    monkeypatch.setattr(retrain, "DATA", tmp_path)
    path = tmp_path / "hourly_audit.jsonl"
    line = '{"start_utc":"2026-11-01T01:00:00Z","load_kw":1}\n'
    path.write_text(line)
    read = Mock(wraps=data_store.read_frame)
    monkeypatch.setattr(data_store, "read_frame", read)
    pipeline._read_audit().iloc[0, 0] = 999
    assert retrain._audit_frame().load_kw.iloc[0] == 1
    assert read.call_count == 1
    data_store.write_text(path, line.replace(":1}", ":2}"))
    assert pipeline._read_audit().load_kw.iloc[0] == 2
    data_store.remove(path)
    path.write_text(line)
    assert pipeline._read_audit().load_kw.iloc[0] == 1


def test_forecast_history_refreshes_on_replace(tmp_path, monkeypatch):
    path = tmp_path / "forecast_log.jsonl"
    path.write_text('{"n":1}\n')
    read = Mock(wraps=learning.read_forecast_log)
    monkeypatch.setattr(learning, "read_forecast_log", read)
    for _ in range(2):
        assert learning.ForecastHistory(tmp_path).recent == [{"n": 1}]
    assert read.call_count == 1
    new = tmp_path / "new"
    new.write_text('{"n":2}\n')
    os.utime(new, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns))
    new.replace(path)
    assert learning.ForecastHistory(tmp_path).recent == [{"n": 2}]
    path.unlink()
    assert learning.ForecastHistory(tmp_path).recent == []


def test_bundle_reuses_weights_but_not_live_tilt(tmp_path):
    (tmp_path / "bundle.json").write_text("{}")
    weights = tmp_path / "pv_q050.txt"
    weights.write_text("A")
    load = Mock(side_effect=lambda d: SimpleNamespace(geometry=15, value=weights.read_text()))
    data_store.load_model(load, tmp_path).geometry = 40
    model = data_store.load_model(load, tmp_path)
    assert model.geometry == 15 and model.value == "A" and load.call_count == 1
    weights.write_text("B")
    assert data_store.load_model(load, tmp_path).value == "B"
    (tmp_path / "bundle.json").write_text('{"updated":true}')
    data_store.load_model(load, tmp_path)
    assert load.call_count == 3


def test_sun_reuse_only_within_one_run_and_time_grid(monkeypatch):
    times = pd.date_range("2026-10-25T07:00Z", periods=5, freq="h")
    site = pv.PvGeometry(46, 31, 30, 180, 7)
    expected = pv.clear_sky_power_kw(site, times)
    get = Mock(wraps=pv.pvlib.location.Location.get_solarposition)
    monkeypatch.setattr(
        pv.pvlib.location.Location, "get_solarposition", lambda *a, **k: get(*a, **k)
    )
    with pv.solar_cache():
        for _ in range(2):
            pd.testing.assert_series_equal(pv.clear_sky_power_kw(site, times.copy()), expected)
        assert get.call_count == 1
        pv.clear_sky_power_kw(site, times + pd.Timedelta(hours=1))
        pv.clear_sky_power_kw(pv.PvGeometry(45, 31, 30, 180, 7), times)
        assert get.call_count == 3
    pv.clear_sky_power_kw(site, times)
    assert get.call_count > 3


def test_day_grid_reuse_respects_timezone_at_clock_change(monkeypatch):
    import charts

    # Same instant, different local calendars. Berlin repeats an hour, Johannesburg does not.
    berlin = pd.Timestamp("2026-10-25", tz="Europe/Berlin")
    other = berlin.tz_convert("Africa/Johannesburg")
    ranges = Mock(wraps=pd.date_range)
    monkeypatch.setattr(pd, "date_range", ranges)
    assert len(charts.day_hours(berlin)) == 25
    assert len(charts.day_hours(other)) == 24
    assert len(charts.day_hours(berlin)) == 25
    assert ranges.call_count <= 2


def test_status_and_history_summary_refresh(tmp_path, monkeypatch):
    import main

    path = tmp_path / "report.json"
    report = {
        "advisory": {"recommended_floor_soc": 0.3, "current_floor_soc": 0.2, "delta_pp": 10},
        "reserve": {"reserve_kwh": 5, "hold_until_local": "08:00"},
    }
    data_store.write_json(path, report)
    audit = tmp_path / "hourly_audit.jsonl"
    data_store.write_text(audit, "{}\n\n")
    read = Mock(wraps=data_store.read_bytes)
    monkeypatch.setattr(data_store, "read_bytes", read)
    for _ in range(2):
        assert main._report_summary(path)["reserve_kwh"] == 5
        assert data_store.line_count(audit) == 2
    assert read.call_count == 2
    report["reserve"]["reserve_kwh"] = 8
    data_store.write_json(path, report)
    data_store.write_text(audit, "{}")
    assert main._report_summary(path)["reserve_kwh"] == 8
    assert data_store.line_count(audit) == 1


def test_replacement_during_read_does_not_poison_next_snapshot(tmp_path):
    path = tmp_path / "sample.json"
    data_store.write_json(path, {"n": 1})

    @data_store.cached_file()
    def read(file):
        value = data_store.read_json(file)
        if value["n"] == 1:
            data_store.write_json(file, {"n": 2})
        return value

    assert read(path)["n"] == 1
    assert read(path)["n"] == 2


def test_forecast_pairs_keep_overlapping_issues_and_both_repeated_hours():
    hours = pd.date_range("2026-10-25T00:00Z", periods=2, freq="h")
    audit = pd.DataFrame({"load_kw": [2.0, 4.0], "load_filter": "keep"}, index=hours)
    forecasts = ([0.0, 1.0], [1.0, 2.0], [2.0, 3.0])
    entries = [
        learning.log_entry(
            hours[0] - pd.Timedelta(hours=lead),
            hours.tz_convert("Europe/Berlin"),
            forecasts,
            "model",
            forecasts,
            "model",
        )
        for lead in (1, 0)
    ]
    pairs = learning.forecast_pairs(entries, audit, "load", hours[0])
    assert pairs["actual"].tolist() == [2.0, 4.0, 2.0, 4.0]
    assert pairs["lead"].tolist() == [2, 3, 1, 2]
    assert pairs["start"].tolist() == list(hours) * 2
