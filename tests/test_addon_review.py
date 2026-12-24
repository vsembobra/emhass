"""Matched forecasts, tariff-weighted outcomes and command reporting."""

import json
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path[:0] = [str(ADDON / "app"), str(ADDON / "src")]

import pipeline  # noqa: E402

from tests.test_addon_pipeline_run import fake_site  # noqa: E402, F401

UTC = ZoneInfo("UTC")


def test_model_weights_require_out_of_sample_gain_and_clean_shared_hours():
    starts = pd.date_range("2026-10-01", periods=24 * 10, freq="h", tz="UTC")
    audit = pd.DataFrame({"pv_measured_kw": 1.0, "pv_filter": "keep", "solar_elevation_deg": 30}, index=starts)
    log = []
    for start in starts[::24]:
        hours = pd.date_range(start, periods=24, freq="h")
        log.append({"issue_utc": start.isoformat(), "starts_utc": hours.astype(str).tolist(),
                    "weather_p50": {m: [v] * 24 for m, v in
                                    {"auto": 2, "ecmwf": 1, "icon": 3, "gfs": 2}.items()}})
    def compare():
        return pipeline.review.weather_weights(log, audit, starts[-1], UTC)

    result = compare()
    assert result["status"] == "on"
    assert result["weights"]["ecmwf"] > 0.8
    assert sum(result["weights"].values()) == pytest.approx(1)
    audit.loc[starts[120]:, "pv_measured_kw"] = 2
    assert compare()["weights"] == {"auto": 1}
    audit.loc[starts[120]:, "pv_filter"] = "possible_curtailment"
    assert compare()["status"] == "collecting"


def test_auto_weather_logs_all_sources_and_skips_stale_inputs(fake_site, monkeypatch):  # noqa: F811
    weather = pipeline.archive_weather
    calls = []

    def fetch(site):
        model = site["open_meteo_model"]
        calls.append(model)
        frame, name, _ = weather(site)
        return frame, name, model == "gfs"

    monkeypatch.setattr(pipeline, "archive_weather", fetch)
    report = pipeline.run()
    assert set(calls) == {"auto", "ecmwf", "icon", "gfs"}
    assert report["data"]["weather_comparison"]["status"] == "unavailable"
    calls.clear()
    fake_site["setup"](open_meteo_model="icon")
    assert "weather_comparison" not in pipeline.run()["data"]
    assert calls == ["icon"]


def test_metrics_count_unrestricted_outage_and_separate_total_error(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    monkeypatch.setattr(pipeline, "METRICS", tmp_path / "metrics.jsonl")
    starts = pd.date_range("2026-10-01", periods=24, freq="h", tz="UTC")
    audit = pd.DataFrame({"pv_measured_kw": [1, 3] + [5] * 22, "pv_filter": "grid_quality",
                          "possible_pv_curtailment": [False, False] + [True] * 22,
                          "solar_elevation_deg": 30, "load_kw": 2, "load_filter": "keep"}, index=starts)
    hourly = {f"{target}_{q}_kw": [2] * 24 for target in ("load", "pv") for q in ("p10", "p50", "p90")}
    hourly["starts_utc"] = starts.astype(str).tolist()
    pipeline.data_store.write_json(tmp_path / "shadow_reports/x.json",
                                   {"issue_utc": starts[0].isoformat(), "hourly": hourly})
    pipeline.update_metrics(audit, UTC)
    row = json.loads(pipeline.data_store.read_text(pipeline.METRICS))
    assert row["pv"]["hours"] == 2
    assert row["pv"]["total_error_kwh"] == 0
    assert row["pv"]["mae_kw"] == 1


def test_metrics_without_weather_still_measure_load(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    monkeypatch.setattr(pipeline, "METRICS", tmp_path / "metrics.jsonl")
    starts = pd.date_range("2026-10-01", periods=24, freq="h", tz="UTC")
    audit = pd.DataFrame({"pv_measured_kw": 1, "pv_filter": "keep", "solar_elevation_deg": 30,
                          "load_kw": 2, "load_filter": "keep"}, index=starts)
    hourly = {f"{target}_{q}_kw": [0] * 24 for target in ("load", "pv") for q in ("p10", "p50", "p90")}
    hourly["starts_utc"] = starts.astype(str).tolist()
    report = {"issue_utc": starts[0].isoformat(), "hourly": hourly, "pv_forecast_kwh_24h": None}
    pipeline.data_store.write_json(tmp_path / "shadow_reports/x.json", report)
    pipeline.update_metrics(audit, UTC)
    row = json.loads(pipeline.data_store.read_text(pipeline.METRICS))
    assert row["pv"] is None and row["load"]["hours"] == 24


def test_horizons_without_weather_still_measure_load():
    starts = pd.date_range("2026-10-01", periods=3, freq="h", tz="UTC")
    audit = pd.DataFrame({"pv_measured_kw": 1, "pv_filter": "keep", "solar_elevation_deg": 30,
                          "load_kw": 2, "load_filter": "keep"}, index=starts)
    entry = {"issue_utc": starts[0].isoformat(), "starts_utc": starts.astype(str).tolist(),
             "pv_p50_used": [0] * 3, "pv_available": False, "load_p50_used": [2] * 3}
    result = pipeline.review.horizons([entry], audit, starts[-1], UTC)
    assert set(result["today"]) == {"load"}


def test_horizon_errors_use_issued_predictions_only():
    starts = pd.date_range("2026-10-01 20:00", periods=28, freq="h", tz="UTC")
    audit = pd.DataFrame({"pv_measured_kw": 2, "pv_filter": "keep", "solar_elevation_deg": 30}, index=starts)
    entry = {"issue_utc": starts[0].isoformat(), "starts_utc": starts.astype(str).tolist(),
             "pv_p50_used": [100] + [2] * 3 + [3] * 24, "night_start_utc": starts[3].isoformat()}
    results = pipeline.review.horizons([entry], audit, starts[-1] + pd.Timedelta(hours=1), UTC)
    assert results["next4"]["pv"]["mae_kw"] == 0.25
    assert results["today"]["pv"]["mae_kw"] == 0
    assert results["tomorrow"]["pv"]["mae_kw"] == 1
    assert results["night"]["pv"]["hours"] == 24


def test_measured_savings_apply_original_tariffs_and_refuse_gaps():
    starts = pd.date_range("2026-10-01", periods=24, freq="h", tz="UTC")
    audit = pd.DataFrame({"load_kw": 2.0, "pv_measured_kw": 1.0, "raw_grid_status": "up",
                          "grid_power_kw_raw_sign": [1.0] * 12 + [0.0] * 12}, index=starts)
    plan = {"prices": [1] * 12 + [2] * 12, "savings_day1": 20}
    result = pipeline.review.savings(plan, audit, 10)
    assert result["actual"] == 24
    assert result["hindsight"] == 26
    assert result["forecast_delta"] == 6
    assert result["execution_delta"] == -2
    audit.loc[starts[1], "grid_power_kw_raw_sign"] = None
    assert pipeline.review.savings(plan, audit, 10) is None


def test_replay_reuses_issue_settings_and_day_two_without_leaking_secrets(fake_site, monkeypatch):  # noqa: F811
    fake_site["setup"](tariff_enabled=True, tariff_normal_price=4, solcast_api_key="private")
    report = pipeline.run()
    replay = report["replay"]
    assert "private" not in json.dumps(replay)
    assert replay["options"]["tariff_normal_price"] == 4
    starts = pd.to_datetime(report["hourly"]["starts_utc"], utc=True)
    audit = pd.DataFrame({"load_kw": 2, "pv_measured_kw": 0, "soc_mean": 0.7}, index=starts)
    def solve(hours, pv, load, floors, soc, zones, settings):
        assert len(hours) == len(floors) == 48
        assert soc == 0.6 and settings["tariff_normal_price"] == 4
        assert pv[24:] == replay["pv_day2"]
        return {"p_grid_kw": [1] * 48, "cost_plan_day1": 70}
    monkeypatch.setattr(pipeline.optimize, "run_plan", solve)
    assert pipeline.hindsight_import(report, audit, starts, {}) == 24


def test_auto_uses_proven_weights_for_all_three_quantiles(fake_site, monkeypatch):  # noqa: F811
    weather = pipeline.archive_weather
    def fetch(site):
        frame, name, stale = weather(site)
        return frame.assign(cloud_cover=100 if site["open_meteo_model"] == "icon" else 0), name, stale
    monkeypatch.setattr(pipeline, "archive_weather", fetch)
    monkeypatch.setattr(pipeline.review, "weather_weights", lambda *a: {"weights": {"icon": 1}, "status": "on"})
    pipeline.run()
    [entry] = pipeline.learning.read_forecast_log(fake_site["data"] / "forecast_log.jsonl")
    assert entry["pv"]["p50"] == entry["weather_p50"]["icon"]
    assert entry["pv"]["p50"] != entry["weather_p50"]["auto"]
    # Cloud cover is now only one input. Verify the entire selected band.
    starts = pd.to_datetime(entry["starts_utc"], utc=True)
    icon, _, _ = fetch({"open_meteo_model": "icon"})
    expected = pipeline._fallback_pv_forecast(starts, pipeline.options(), icon)
    for key, curve in zip(("p10", "p50", "p90"), expected, strict=True):
        assert entry["pv"][key] == pytest.approx(curve, abs=.000051)


def test_past_weather_comparisons_survive_the_log_round_trip(fake_site, monkeypatch):  # noqa: F811
    """The next run finds the previous one's forecasts of the same site in the log."""
    seen = []
    real = pipeline.review.weather_weights

    def spy(log, *args):
        seen.append(len(log))
        return real(log, *args)

    monkeypatch.setattr(pipeline.review, "weather_weights", spy)
    pipeline.run()
    pipeline.run()
    fake_site["setup"](panel_azimuth_deg=90.0)
    pipeline.run()
    assert seen == [0, 1, 0]  # another array starts its own comparison


def test_savings_say_how_much_charge_the_battery_gained_or_gave():
    starts = pd.date_range("2026-10-01", periods=24, freq="h", tz="UTC")
    audit = pd.DataFrame({"load_kw": 2.0, "pv_measured_kw": 1.0, "raw_grid_status": "up",
                          "grid_power_kw_raw_sign": 0.0, "soc_mean": [0.9] * 23 + [0.4]}, index=starts)
    plan = {"prices": [1] * 24, "savings_day1": 20}
    assert pipeline.review.savings(plan, audit, None)["soc_change_pct"] == -50
    audit["soc_mean"] = None
    assert pipeline.review.savings(plan, audit, None)["soc_change_pct"] is None
