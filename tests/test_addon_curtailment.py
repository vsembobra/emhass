"""PV censoring on no-export sites: full battery, charge taper, charge saturation."""

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import pipeline  # noqa: E402
import retrain  # noqa: E402

limited = pipeline.pv_sink_limited


def test_full_battery_rule_kept():
    assert limited(0.97, 0.0, 0.0, 0.0)


def test_charge_taper_near_full():
    # 92 %, charging 1 kW, no import, no export: the BMS caps the current.
    assert limited(0.92, 0.0, -1.0, 0.0)


def test_taper_not_flagged_while_importing():
    assert not limited(0.92, 0.0, -1.0, 0.8)


def test_taper_not_flagged_while_discharging():
    # PV below load: the battery covers the gap, nothing is throttled.
    assert not limited(0.92, 0.0, 0.7, 0.0)


def test_charge_saturation_at_mid_soc():
    assert limited(0.5, 0.0, -4.6, 0.0, max_charge_kw=5.0)
    assert not limited(0.5, 0.0, -3.0, 0.0, max_charge_kw=5.0)
    assert not limited(0.5, 0.0, -4.6, 0.0)  # unknown limit: no saturation rule


def test_full_battery_with_the_house_taking_more_than_the_sun_is_not_throttled():
    # 10 kW of load, 6 kW of sun, 99 %: the panels already give all they can.
    assert not limited(0.99, 0.0, 0.0, 4.0, load_kw=10.0)  # the grid covers the rest
    assert not limited(0.99, 0.0, 4.0, 0.0, load_kw=10.0)  # the battery does
    assert not limited(0.99, 0.0, 2.0, 2.0, load_kw=10.0)  # both do


def test_full_battery_with_only_a_trickle_from_the_grid_is_throttled():
    # An inverter that throttles still takes a little from the grid or battery.
    assert limited(0.99, 0.0, 0.0, 0.8, load_kw=10.0)
    assert limited(0.99, 0.0, 0.08, 0.0, load_kw=0.3)
    assert limited(0.99, 0.0, 0.08, 0.0)  # load unknown: the fixed floor alone
    assert not limited(0.99, 0.0, 0.5, 0.0)


def test_hours_stored_as_throttled_by_the_old_rule_are_read_anew():
    index = pd.date_range("2026-06-21 08:00", periods=4, freq="h", tz="UTC")
    audit = pd.DataFrame(
        {
            "pv_filter": ["possible_curtailment"] * 2 + ["grid_quality", "outside_daylight"],
            "possible_pv_curtailment": [True, True, True, False],
            "load_kw": [10.0, 3.0, 10.0, 10.0],
            "battery_power_kw_raw_sign": [0.0, 0.0, 4.0, 4.0],
            "grid_power_kw_raw_sign": [4.0, 0.0, 0.0, 0.0],
        },
        index=index,
    )
    out = pipeline.clear_false_curtailment(audit)
    assert list(out["pv_filter"]) == [
        "keep", "possible_curtailment", "grid_quality", "outside_daylight",
    ]
    assert list(out["possible_pv_curtailment"]) == [False, True, False, False]
    assert list(audit["possible_pv_curtailment"]) == [True, True, True, False]  # input untouched


def test_every_reader_of_the_stored_hours_sees_them_by_the_new_rule(tmp_path, monkeypatch):
    import daily

    row = {
        "start_utc": "2026-06-21T09:00:00.000Z", "pv_filter": "possible_curtailment",
        "possible_pv_curtailment": True, "load_kw": 10.0, "pv_measured_kw": 6.0,
        "battery_power_kw_raw_sign": 0.0, "grid_power_kw_raw_sign": 4.0,
        "soc_mean": 0.99, "export_kwh": 0.0, "raw_grid_status": "up",
    }
    (tmp_path / "hourly_audit.jsonl").write_text(json.dumps(row) + "\n")
    (tmp_path / "options.json").write_text(json.dumps({"time_zone": "UTC"}))
    for module in (pipeline, retrain, daily):
        monkeypatch.setattr(module, "DATA", tmp_path)
    assert list(pipeline._read_audit()["pv_filter"]) == ["keep"]
    assert list(retrain._audit_frame()["pv_filter"]) == ["keep"]
    (day,) = daily.daily_stats(1, now=pd.Timestamp("2026-06-21 12:00", tz="UTC"))
    assert day["pv_curtailed_hours"] == 0


def test_export_means_a_sink_existed():
    assert not limited(0.97, 0.5, 0.0, 0.0)
    assert not limited(0.92, 0.5, -1.0, 0.0)


@pytest.mark.parametrize("missing", [None, float("nan")])
def test_unknown_values_never_flag(missing):
    assert not limited(missing, 0.0, -1.0, 0.0)
    assert not limited(0.97, missing, -1.0, 0.0)
    assert not limited(0.92, 0.0, missing, 0.0)


def test_mask_tolerates_missing_columns():
    index = pd.date_range("2026-06-21 08:00", periods=3, freq="h", tz="UTC")
    audit = pd.DataFrame(
        {"soc_mean": [0.92, 0.5, np.nan], "export_kwh": [0.0, 0.0, 0.0]}, index=index
    )
    # No battery/grid columns: only the full-battery rule can fire.
    assert list(pipeline.pv_sink_limited_mask(audit, 5.0)) == [False, False, False]
    audit["battery_power_kw_raw_sign"] = [-1.0, -4.8, -1.0]
    assert list(pipeline.pv_sink_limited_mask(audit, 5.0)) == [True, True, False]


from tests.test_addon_pipeline_run import fake_site  # noqa: E402, F401

NOON = datetime(2026, 6, 21, 9, 0, tzinfo=UTC)  # 12:00 local at 45N 34E


def _states(value, minutes=-5):
    at = (NOON + timedelta(minutes=minutes)).isoformat()
    return [{"state": str(value), "last_changed": at, "last_updated": at}]


def _audit_row(
    soc_pct, battery_w, max_charge_kw, export_counter="sensor.export", grid_w=0, load_w=500
):
    ent = {
        "mean_sensors": {
            "load_kw": ("sensor.load", 0.001),
            "critical_load_kw": ("sensor.ups", 0.001),
            "pv_measured_kw": ("sensor.pv", 0.001),
            "battery_power_kw_raw_sign": ("sensor.battery", 0.001),
            "grid_power_kw_raw_sign": ("sensor.grid", 0.001),
        },
        "voltages": {},
        "soc": "sensor.soc",
        "export_counter": export_counter,
        "grid_binary": "binary_sensor.grid",
    }
    history = {
        "sensor.load": _states(load_w),
        "sensor.ups": _states(300),
        "sensor.pv": _states(load_w - battery_w - grid_w),
        "sensor.battery": _states(battery_w),
        "sensor.grid": _states(grid_w),
        "sensor.soc": _states(soc_pct, minutes=20),
        "sensor.export": _states(100.0, minutes=-30) + _states(100.0, minutes=70),
        "binary_sensor.grid": _states("on", minutes=-600),
    }
    (row,) = pipeline.build_audit_rows(
        history, [NOON], 45.0, 34.0, ent, max_charge_kw=max_charge_kw
    )
    return row


def test_audit_flags_taper_hour():
    row = _audit_row(92, -1000, 5.0)
    assert row["pv_filter"] == "possible_curtailment"
    assert row["possible_pv_curtailment"] is True


def test_audit_flags_saturated_hour():
    assert _audit_row(50, -4800, 5.0)["pv_filter"] == "possible_curtailment"


def test_audit_keeps_a_full_battery_hour_the_sun_could_not_cover():
    assert _audit_row(99, 0, 5.0, grid_w=4000, load_w=10000)["pv_filter"] == "keep"
    assert _audit_row(99, 0, 5.0, grid_w=800, load_w=10000)["pv_filter"] == "possible_curtailment"


def test_audit_keeps_unconstrained_hour():
    assert _audit_row(50, -2000, 5.0)["pv_filter"] == "keep"


def test_retrain_takes_censored_rows_recorded_before_the_fix_as_lower_bounds(monkeypatch, tmp_path):
    monkeypatch.setattr(retrain, "MODELS", tmp_path)
    index = pd.date_range("2026-06-21 06:00", periods=6, freq="h", tz="UTC")
    audit = pd.DataFrame(
        {
            "pv_measured_kw": [2.0, 3.0, 4.0, 4.0, 3.0, 2.0],
            # Old rows: classified with the SOC >= 95 % rule only.
            "pv_filter": ["keep"] * 6,
            "soc_mean": [0.5, 0.5, 0.92, 0.93, 0.5, 0.5],
            "export_kwh": [0.0] * 6,
            "battery_power_kw_raw_sign": [-1.0, -4.8, -1.0, -0.5, -1.0, -1.0],
            "grid_power_kw_raw_sign": [0.0] * 6,
        },
        index=index,
    )
    weather = pd.DataFrame(
        {
            "shortwave_radiation_previous_day1": 600.0,
            "direct_normal_irradiance_previous_day1": 500.0,
            "diffuse_radiation_previous_day1": 100.0,
            "cloud_cover_previous_day1": 20.0,
            "temperature_2m_previous_day1": 20.0,
        },
        # Radiation stamped T is the mean of the hour before T: the last
        # audit hour needs the stamp one hour after it.
        index=index.append(index[-1:] + pd.Timedelta(hours=1)),
    )
    captured = {}

    def fake_fit(train, *args, **kwargs):
        captured["train"] = train
        captured["lower_bound"] = kwargs["lower_bound"]
        raise RuntimeError("stop after capture")

    monkeypatch.setattr(retrain.PvQuantileBundle, "fit", fake_fit)
    site = {
        "latitude": 45.0,
        "longitude": 34.0,
        "panel_tilt_deg": 26.0,
        "panel_azimuth_deg": 180.0,
        "panel_kwp": 7.0,
        "max_charge_kw": 5.0,
    }
    with pytest.raises(RuntimeError, match="stop after capture"):
        retrain._retrain_pv(audit, site, weather)
    # Censored by today's rules: kept as lower bounds, not as exact targets.
    assert captured["train"]["pv_measured_kw"].notna().all()
    assert captured["lower_bound"].tolist() == [False, True, True, True, False, False]


def test_fill_audit_temperature_creates_missing_column():
    index = pd.date_range("2026-01-01", periods=3, freq="h", tz="UTC")
    audit = pd.DataFrame({"load_kw": [1.0, 1.0, 1.0]}, index=index)
    weather = pd.DataFrame({"temperature_2m_previous_day1": [4.0, 5.0, 6.0]}, index=index)
    out = retrain._fill_audit_temperature(audit, weather)
    assert list(out["temp_air_observed_c"]) == [4.0, 5.0, 6.0]
    assert retrain._fill_audit_temperature(audit, None)["temp_air_observed_c"].isna().all()


def test_site_without_an_export_counter_still_gets_pv_targets():
    """The counter is optional; without it every daylight row used to be unusable."""
    for blank in ("", "none"):
        row = _audit_row(50, -2000, 5.0, export_counter=blank)
        assert row["export_kwh"] == 0.0 and row["pv_filter"] == "keep"
    assert _audit_row(92, -1000, 5.0, export_counter="")["pv_filter"] == "possible_curtailment"
    # A configured counter with no reading is still an unusable row.
    ent_row = _audit_row(50, -2000, 5.0, export_counter="sensor.absent")
    assert ent_row["export_kwh"] is None and ent_row["pv_filter"] == "missing_or_invalid_export"


def test_rows_written_before_export_was_assumed_zero_are_relabelled_for_training():
    index = pd.date_range("2026-06-21 09:00", periods=4, freq="h", tz="UTC")
    audit = pd.DataFrame(
        {
            "pv_filter": ["missing_or_invalid_export"] * 3 + ["outside_daylight"],
            "soc_mean": [0.5, 0.97, np.nan, 0.5],
            "grid_quality": ["recorded_up", "recorded_up", "recorded_up", "recorded_up"],
            "possible_pv_curtailment": False,
        },
        index=index,
    )
    out = pipeline.assume_no_export(audit, {"export_counter": ""}, 5.0)
    assert list(out["pv_filter"]) == [
        "keep", "possible_curtailment", "missing_or_invalid_export", "outside_daylight",
    ]
    assert list(out["possible_pv_curtailment"]) == [False, True, False, False]
    assert list(audit["pv_filter"])[:2] == ["missing_or_invalid_export"] * 2  # the input is untouched
    with_counter = pipeline.assume_no_export(audit, {"export_counter": "sensor.export"}, 5.0)
    assert with_counter is audit


def test_a_site_that_exports_without_a_counter_is_not_taken_for_throttled():
    """Full battery, 2 kW flowing to the grid: the panels gave all they could.
    Read as "no export" the hour was a lower bound and pushed the forecast up."""
    row = _audit_row(98, 0, 5.0, export_counter="", grid_w=-2000)
    assert row["export_kwh"] == 2.0
    assert row["pv_filter"] == "keep"
    # No flow to the grid: the full battery still means throttled panels.
    idle = _audit_row(98, 0, 5.0, export_counter="", grid_w=-20)
    assert (idle["export_kwh"], idle["pv_filter"]) == (0.0, "possible_curtailment")
    # Rows written before 0.34.0 are relabelled the same way.
    audit = pd.DataFrame(
        [dict(row, export_kwh=None, pv_filter="missing_or_invalid_export")],
        index=pd.DatetimeIndex([NOON]),
    )
    out = pipeline.assume_no_export(audit, {"export_counter": ""}, 5.0)
    assert (out["export_kwh"].iloc[0], out["pv_filter"].iloc[0]) == (2.0, "keep")


def test_the_run_reads_old_rows_of_a_counterless_site_like_the_retrain(fake_site, monkeypatch):  # noqa: F811
    """Only the retrain relabelled them: the nowcast and the stage checks of
    the run had no measured PV for hours the model was trained on."""
    seen = []
    relabel = pipeline.assume_no_export

    def spy(audit, ent, max_charge_kw=None):
        seen.append(max_charge_kw)
        return relabel(audit, ent, max_charge_kw)

    monkeypatch.setattr(pipeline, "assume_no_export", spy)
    fake_site["setup"](max_charge_kw=4.0)
    pipeline.run()
    assert seen == [4.0]


def test_charge_evidence_is_causal_and_only_relaxes_saturation():
    hours = pd.date_range("2026-01-01 12:00", periods=7, freq="D", tz="UTC")
    audit = pd.DataFrame({
        "pv_filter": "possible_curtailment", "pv_measured_kw": 7., "solar_elevation_deg": 30.,
        "soc_mean": [.6, .6, .6, .6, .96, .6, .6], "export_kwh": 0.,
        "battery_power_kw_raw_sign": [-6., -4., -6., -4., -4., -5.9, -4.],
        "grid_power_kw_raw_sign": .01, "possible_pv_curtailment": True,
    }, index=hours)
    audit.loc[hours[-1], "pv_filter"] = "snow_cover"
    mask = retrain._charge_headroom(audit, 3.6)
    assert mask.tolist() == [False, False, False, True, False, False, False]
    assert not retrain._charge_headroom(audit.assign(grid_power_kw_raw_sign=2.), 3.6).any()
    assert not retrain._charge_headroom(audit, None).any()
    assert not retrain._charge_headroom(audit.iloc[:3], 3.6).any()
    assert audit.possible_pv_curtailment.all()
