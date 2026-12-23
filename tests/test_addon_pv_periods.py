"""Local commissioning dates must separate station measurements and model inputs."""

# ruff: noqa: E402
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

ADDON = Path(__file__).resolve().parents[1] / "addon_emhass_shadow"
sys.path[:0] = [str(ADDON / "app"), str(ADDON / "src")]
import discovery
import mppt
import options_meta
import pipeline
import retrain
import shading

from tests.test_addon_pv_geometry_retrain import _frame
from tests.test_addon_shading import site


def changed():
    opts = site()
    opts["extra_pv_arrays"][0]["start"] = "2026-11-20"
    return opts


def test_dates_validated_and_change_both_scopes():
    opts = changed()
    for date in ("2025-02-29", "2026-13-01", "20260101", True):
        with pytest.raises(ValueError):
            options_meta.coerce_option("panel_start", date)
    assert options_meta.coerce_option("panel_start", "") == ""
    assert (
        options_meta.coerce_option("extra_pv_arrays", opts["extra_pv_arrays"])
        == opts["extra_pv_arrays"]
    )
    assert mppt.scope(opts, None) != mppt.scope(site(), None)
    assert pipeline.pv_scope(opts, opts, None, "model") != pipeline.pv_scope(
        opts, site(), None, "model"
    )


def test_previous_versions_cannot_overlap_and_support_removal():
    import pv_periods

    opts = changed()
    old = dict(opts["extra_pv_arrays"][0], start="", until="2026-11-20", kwp=2)
    opts["pv_history"] = options_meta.coerce_option("pv_history", [old])
    assert pv_periods.capacity(opts, "2026-11-19") == 6
    assert pv_periods.capacity(opts, "2026-11-20") == 7
    opts["extra_pv_arrays"] = []
    assert pv_periods.capacity(opts, "2026-11-20") == 4
    with pytest.raises(ValueError):
        options_meta.coerce_option("pv_history", [old, old])


def inputs():
    audit, weather = _frame()

    def repeat(frame):
        return pd.concat([frame.shift(n, freq="D") for n in [-1, 0, 1]])

    return repeat(audit), repeat(weather)


def test_historical_weather_and_denominator_follow_installed_panels():
    from emhass.pv_quantiles import clear_sky_power_kw

    audit, weather = inputs()
    opts = changed()
    g = retrain.configured_geometry(opts)
    old = retrain.configured_geometry(dict(opts, extra_pv_arrays=[]))
    frame, fit, lower = retrain._pv_frames(g, weather, audit, opts)
    past = frame.iloc[:6]
    expected = pipeline.pv_weather_frame(old, weather, audit.index[:6], "_previous_day1")
    assert past.poa_forecast_kw.tolist() == pytest.approx(expected.poa_forecast_kw.tolist())
    assert fit.historical_clearsky_kw.iloc[:6].tolist() == pytest.approx(
        clear_sky_power_kw(old, past.index).tolist()
    )
    assert fit.iloc[6:12].pv_measured_kw.isna().all()
    assert not lower.iloc[6:12].any()
    assert frame.pv_measured_kw.notna().sum() == 12
    assert audit.pv_measured_kw.notna().sum() == 18


def test_sustained_start_is_persisted_but_not_a_gap_or_repair(tmp_path):
    import pv_periods

    opts = site()
    (tmp_path / "options.json").write_text(json.dumps(opts))
    index = pd.date_range("2026-04-01", periods=24 * 14, freq="h", tz="UTC")
    power = pd.DataFrame({"sensor.one": 2.0, "sensor.two": [0.0] * 240 + [1.0] * 96}, index=index)
    for early in [1.0, float("nan")]:
        other = power.copy()
        other.iloc[:240, 1] = early
        assert not pv_periods.detect(opts, other)
    pv_periods.remember(tmp_path, opts, power)
    saved = discovery.load_options(tmp_path)
    assert pv_periods.latest(saved) == "2026-04-11"
    opts["extra_pv_arrays"][0]["start"] = "2026-04-12"
    (tmp_path / "options.json").write_text(json.dumps(opts))
    assert pv_periods.latest(discovery.load_options(tmp_path)) == "2026-04-12"


def test_manual_start_masks_only_changed_input_in_local_time():
    t = pd.date_range("2026-11-19 22:00", periods=3, freq="h", tz="UTC")
    p = pd.DataFrame({"sensor.one": 1.0, "sensor.two": 1.0}, index=t)
    clean, _ = shading.operating_power(changed(), p)
    assert clean["sensor.one"].notna().all()
    assert clean["sensor.two"].isna().tolist() == [True, False, False]


def test_pre_start_yield_excludes_inactive_sensor_and_rechecks_cached_data(tmp_path, monkeypatch):
    from tests.test_addon_array_energy import history, read
    from tests.test_addon_array_energy import site as energy_site

    rows = history()
    rows["sensor.west"] = rows["sensor.west"][:2]
    rows["sensor.production"][-1]["state"] = "102"
    assert read(monkeypatch, tmp_path, rows)["partial"]
    opts = energy_site()
    opts["extra_pv_arrays"][0]["start"] = "2026-06-11"
    day = read(monkeypatch, tmp_path, {}, opts)
    assert day["arrays"][1]["inactive"] and day["arrays"][1]["kwh"] is None
    assert not day["partial"]
    assert day["meters"][0]["status"] == "matched"
    assert day["arrays"][0]["kwp"] == 4


def test_old_half_capacity_training_does_not_halve_today_forecast():
    from emhass.pv_quantiles import PvQuantileBundle
    from tests.test_addon_pv_lower_bound import FAST, GEOMETRY
    from tests.test_addon_pv_lower_bound import _frame as synthetic

    frame, _, clear = synthetic()
    frame["historical_clearsky_kw"] = clear / 2
    frame["pv_measured_kw"] = clear * 0.4
    model = PvQuantileBundle.fit(frame, GEOMETRY, params=FAST)
    predicted = model.predict(frame.drop(columns="historical_clearsky_kw"))
    assert predicted.pv_p50_kw.max() == pytest.approx(clear.max() * 0.8, rel=0.02)


def test_insufficient_current_measurements_do_not_promote_historical_model(tmp_path):
    audit, weather = inputs()
    opts = changed()
    with pytest.raises(ValueError, match="24"):
        retrain._fit_pv(tmp_path / "pv", audit, opts, weather)
    assert not (tmp_path / "pv" / "bundle.json").exists()


def test_first_training_sees_start_and_restored_earlier_production_clears_it(tmp_path, monkeypatch):
    import pv_periods

    from tests.test_addon_shading import history

    opts = site()
    audit, stats = history("2026-06-01", 26, lambda h: h.day >= 17)
    monkeypatch.setattr(
        pipeline, "ha_get", lambda *a, **kw: {"attributes": {"unit_of_measurement": "W"}}
    )
    monkeypatch.setattr(pipeline, "fetch_statistics", lambda *a: stats)
    mppt.training_history(tmp_path, opts, audit)
    assert pv_periods.latest(opts) == "2026-06-17"
    audit, stats = history("2026-06-01", 26, lambda h: (h.day < 5) | (h.day >= 17))
    mppt.training_history(tmp_path, opts, audit)
    assert not pv_periods.latest(opts)
    assert not pv_periods.latest(pv_periods.load(tmp_path, site()))


def test_previous_layout_cache_survives_new_sensor(monkeypatch, tmp_path):
    from tests.test_addon_array_energy import history, read
    from tests.test_addon_array_energy import site as energy_site

    rows = history()
    opts = energy_site()
    opts["extra_pv_arrays"] = []
    rows["sensor.production"][-1]["state"] = "102"
    first = read(monkeypatch, tmp_path, rows, opts)
    opts = energy_site()
    opts["extra_pv_arrays"][0]["start"] = "2026-06-11"
    restored = read(monkeypatch, tmp_path, {}, opts)
    assert restored["arrays"][0]["kwh"] == first["arrays"][0]["kwh"] == pytest.approx(2)
    assert restored["arrays"][1]["inactive"]
    assert restored["meters"][0]["status"] == "matched"


def test_unavailable_new_sensor_does_not_erase_existing_training(monkeypatch, tmp_path):
    from tests.test_addon_shading import history

    opts = site()
    opts["extra_pv_arrays"][0]["start"] = "2026-06-17"
    audit, stats = history("2026-06-01", 26, lambda h: h.day >= 17)
    stats["sensor.two"] = stats["sensor.two"][16 * 24 :]
    monkeypatch.setattr(
        pipeline, "ha_get", lambda *a, **kw: {"attributes": {"unit_of_measurement": "W"}}
    )
    monkeypatch.setattr(pipeline, "fetch_statistics", lambda *a: stats)
    fitted = []
    monkeypatch.setattr(
        retrain, "_fit_pv", lambda path, part, *a: fitted.append(part.pv_measured_kw)
    )
    mppt.train(tmp_path, opts, audit, None)
    assert fitted[0].loc["2026-06-02 11:00"] > 0
    assert pd.isna(fitted[1].loc["2026-06-02 11:00"])


def test_insufficient_new_data_cannot_reuse_existing_station_model(tmp_path):
    audit, weather = _frame()
    extended = pd.concat([audit.shift(n, freq="D") for n in range(-16, 2)])
    forecasts = pd.concat([weather.shift(n, freq="D") for n in range(-16, 2)])
    path = tmp_path / "model"
    original = site()
    retrain._fit_pv(path, extended, original, forecasts)
    import pv_periods

    assert pv_periods.compatible(path, original)
    assert not pv_periods.compatible(path, changed())
    with pytest.raises(ValueError, match="24"):
        retrain._fit_pv(path, extended, changed(), forecasts)


def test_fresh_duel_compares_same_post_change_dates_and_stamps_live_bundle(tmp_path):
    import pv_periods

    audit, weather = _frame()
    audit = pd.concat([audit.shift(n, freq="D") for n in range(-15, 31)])
    weather = pd.concat([weather.shift(n, freq="D") for n in range(-15, 31)])
    opts = changed()
    path = tmp_path / "model"
    stats = retrain._fit_pv(path, audit, opts, weather)
    assert stats["status"] == "promoted"
    assert stats["current_hours"] == 180
    assert set(stats["period_mae_kw"]) == {"current", "historical"}
    assert pd.Timestamp(stats["holdout_from"]) > pd.Timestamp("2026-11-20", tz="UTC")
    assert pv_periods.compatible(path, opts)
    assert not pv_periods.compatible(path, site())
    opts["extra_pv_arrays"][0]["start"] = "2026-11-21"
    assert not pv_periods.compatible(path, opts)


def test_supervisor_round_trip_history_and_earlier_installation(tmp_path, monkeypatch):
    from tests.test_addon_options import _patch_supervisor

    opts = changed()
    posted = _patch_supervisor(monkeypatch, tmp_path, opts)
    old = dict(opts["extra_pv_arrays"][0], kwp=2, start="2026-08-01", until="2026-11-20")
    assert pipeline.validate_options({"pv_history": [dict(old, until="2026-11-21")]})
    assert pipeline.validate_options({"panel_start": "2999-01-01"})
    pipeline.update_options({"pv_history": [old], "panel_start": "2026-01-01"})
    saved = posted["body"]["options"]
    assert saved["pv_history"] == [old]
    assert saved["panel_start"] == "2026-01-01"
    assert pipeline.options()["pv_history"] == [old]


def test_rolling_window_cannot_move_commissioning_to_a_later_repair(tmp_path):
    import pv_periods

    from tests.test_addon_shading import history

    opts = site()
    for year in (2025, 2026):
        audit, stats = history(f"{year}-06-01", 26, lambda h: h.day >= 17)
        power = shading.hourly_power(stats, list(stats), audit.index, pipeline._stat_hour)
        pv_periods.remember(tmp_path, opts, power)
    assert pv_periods.latest(opts) == "2025-06-17"


def test_notice_reports_capacity_before_and_after_previous_replacement():
    opts = site()
    opts["_pv_starts"] = {"sensor.two": "2026-11-06"}
    opts["pv_history"] = [
        {
            "name": "East",
            "mppt": "sensor.one",
            "kwp": 2,
            "tilt_deg": 25,
            "azimuth_deg": 180,
            "until": "2026-10-01",
        }
    ]
    groups = options_meta.options_view(opts)
    field = next(i for g in groups for i in g["items"] if i["key"] == "panel_start")
    assert field["changes"] == {"sensor.two": {"date": "2026-11-06", "before": 4, "after": 7}}


def test_retired_sensor_does_not_prevent_archiving_remaining_arrays(monkeypatch, tmp_path):
    from tests.test_addon_array_energy import history, read
    from tests.test_addon_array_energy import site as energy_site

    opts = energy_site()
    opts["pv_history"] = [dict(opts["extra_pv_arrays"].pop(), until="2026-06-03")]
    rows = history()
    del rows["sensor.west"]
    rows["sensor.production"][-1]["state"] = "102"
    first = read(monkeypatch, tmp_path, rows, opts)
    assert not first["partial"]
    assert read(monkeypatch, tmp_path, {}, opts)["arrays"][0]["kwh"] == pytest.approx(2)
