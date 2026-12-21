"""Throttled PV hours teach P10/P50 as "at least this much" instead of being dropped."""

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import retrain  # noqa: E402

from emhass.pv_quantiles import (  # noqa: E402
    TARGET_METHOD,
    PvGeometry,
    PvQuantileBundle,
    clear_sky_power_kw,
)
from tests.test_addon_pv_geometry_retrain import SITE  # noqa: E402

FAST = {"n_estimators": 30, "num_leaves": 7, "min_child_samples": 5}
GEOMETRY = PvGeometry(latitude=41.0, longitude=28.6, tilt_deg=35, azimuth_deg=210, kwp=7.0)


def _frame(days=20):
    """Same weather every hour; 30 % of daylight hours measured at 0.5 of
    clear sky, the other 70 % throttled at 0.8 (the array could give more)."""
    index = pd.date_range("2026-06-01", periods=days * 24, freq="h", tz="UTC")
    clearsky = clear_sky_power_kw(GEOMETRY, index).to_numpy()
    bound = np.random.default_rng(3).random(len(index)) < 0.7
    frame = pd.DataFrame(
        {
            "pv_measured_kw": np.where(bound, 0.8, 0.5) * clearsky,
            "poa_forecast_kw": clearsky * 0.75,
            "cloud_cover_pct": 30.0,
            "temp_air_c": 20.0,
        },
        index=index,
    )
    return frame, pd.Series(bound, index=index), clearsky


def _midday_ratio(bundle, frame, clearsky):
    prediction = bundle.predict(frame)
    day = clearsky > 2.0
    return {q: float(np.median(prediction[f"pv_{q}_kw"].to_numpy()[day] / clearsky[day]))
            for q in ("p10", "p50", "p90")}


def test_lower_bounds_lift_p50_but_not_p90():
    frame, bound, clearsky = _frame()
    dropped = frame.copy()
    dropped.loc[bound.to_numpy(), "pv_measured_kw"] = np.nan  # what the add-on did before
    old = _midday_ratio(PvQuantileBundle.fit(dropped, GEOMETRY, params=FAST), frame, clearsky)
    new_bundle = PvQuantileBundle.fit(frame, GEOMETRY, params=FAST, lower_bound=bound)
    new = _midday_ratio(new_bundle, frame, clearsky)
    assert old["p50"] < 0.55  # only the low hours were seen
    assert new["p50"] > 0.75  # most hours gave at least 0.8
    # P90 learned on exact rows alone (0.5) is raised to the new P50, never below it.
    assert new["p90"] >= new["p50"]
    assert old["p90"] < 0.55
    assert new["p10"] < 0.6  # the low hours are still a tenth of the sample
    assert new_bundle.lower_bound_rows == int((bound & (pd.Series(clearsky, index=frame.index) >= 0.1)).sum())
    assert new_bundle.target_method == TARGET_METHOD


def test_without_lower_bounds_the_fit_is_unchanged():
    frame, _, _ = _frame(days=10)
    bundle = PvQuantileBundle.fit(frame, GEOMETRY, params=FAST)
    assert bundle.target_method is None and bundle.lower_bound_rows == 0


def test_the_method_survives_save_and_load(tmp_path):
    frame, bound, _ = _frame(days=10)
    PvQuantileBundle.fit(frame, GEOMETRY, params=FAST, lower_bound=bound).save(tmp_path)
    loaded = PvQuantileBundle.load(tmp_path)
    assert loaded.target_method == TARGET_METHOD
    assert loaded.lower_bound_rows > 0
    # Bundles saved before the method existed load as "no method".
    meta = json.loads((tmp_path / "bundle.json").read_text())
    for key in ("target_method", "lower_bound_rows"):
        meta.pop(key)
    (tmp_path / "bundle.json").write_text(json.dumps(meta))
    old = PvQuantileBundle.load(tmp_path)
    assert old.target_method is None and old.lower_bound_rows == 0


def _site_history(days=10):
    index = pd.date_range(end=pd.Timestamp("2026-11-20 00:00", tz="UTC"), periods=days * 24, freq="h")
    geometry = PvGeometry(41.0, 28.6, 35.0, 210.0, 7.0)
    clearsky = clear_sky_power_kw(geometry, index).to_numpy()
    audit = pd.DataFrame(
        {
            "pv_measured_kw": 0.6 * clearsky,
            "pv_filter": np.where(clearsky > 0.1, "keep", "outside_daylight"),
            "soc_mean": 0.5,
            "export_kwh": 0.0,
            "battery_power_kw_raw_sign": -1.0,
            "grid_power_kw_raw_sign": 0.0,
        },
        index=index,
    )
    weather = pd.DataFrame(
        {
            "shortwave_radiation_previous_day1": 500.0,
            "direct_normal_irradiance_previous_day1": 400.0,
            "diffuse_radiation_previous_day1": 100.0,
            "cloud_cover_previous_day1": 20.0,
            "temperature_2m_previous_day1": 10.0,
        },
        index=index.append(index[-1:] + pd.Timedelta(hours=1)),
    )
    return audit, weather


class _OldChampion:
    """A champion fitted before lower bounds existed."""

    geometry = PvGeometry(41.0, 28.6, 35.0, 210.0, 7.0)
    ratio_max = 1.2
    min_clearsky_kw = 0.1
    trained_until = "2026-11-19T23:00:00+00:00"  # no fresh hours to compare on


def test_a_champion_of_the_old_method_is_rebuilt_once(monkeypatch, tmp_path):
    monkeypatch.setattr(retrain, "MODELS", tmp_path)
    monkeypatch.setattr(retrain, "_try_load", lambda loader, path: _OldChampion())
    audit, weather = _site_history()
    site = {**SITE, "panel_azimuth_deg": 210.0}
    result = retrain._retrain_pv(audit, site, weather)
    assert result["status"] == "promoted"
    assert result["target_method_changed"] is True
    saved = json.loads((tmp_path / "pv_quantiles_v2" / "bundle.json").read_text())
    assert saved["target_method"] == TARGET_METHOD


def test_a_champion_of_the_current_method_is_kept_without_fresh_data(monkeypatch, tmp_path):
    monkeypatch.setattr(retrain, "MODELS", tmp_path)
    champion = _OldChampion()
    champion.target_method = TARGET_METHOD
    monkeypatch.setattr(retrain, "_try_load", lambda loader, path: champion)
    audit, weather = _site_history()
    result = retrain._retrain_pv(audit, {**SITE, "panel_azimuth_deg": 210.0}, weather)
    assert result["status"] == "kept" and "target_method_changed" not in result


def _saved_model(monkeypatch, tmp_path, target_method):
    """A live PV model fitted by ``target_method``, the retrain schedule off."""
    monkeypatch.setattr(retrain, "MODELS", tmp_path)
    monkeypatch.setattr(retrain, "DATA", tmp_path)
    monkeypatch.setattr(retrain, "STATE", tmp_path / "retrain_state.json")
    monkeypatch.setattr(retrain, "_enabled", lambda: False)
    monkeypatch.setattr(retrain.hardware, "outdated", lambda data: False)
    bundle = tmp_path / retrain.pipeline.PV_MODEL / "bundle.json"
    bundle.parent.mkdir()
    bundle.write_text(json.dumps({"target_method": target_method}))


def test_a_model_of_an_older_fitting_method_is_retrained_at_once_and_only_once(monkeypatch, tmp_path):
    """Even with the schedule off: it learned hours with a full battery as "at
    least this much" where the panels gave all they could."""
    _saved_model(monkeypatch, tmp_path, "lower-bound-p10-p50-v1")
    audit, weather = _site_history()
    fits = []
    monkeypatch.setattr(retrain, "_audit_frame", lambda: audit)
    monkeypatch.setattr(retrain, "_ensure_weather_history", lambda site, first: weather)
    monkeypatch.setattr(retrain, "_retrain_load", lambda *a: {"status": "kept"})
    monkeypatch.setattr(retrain, "_retrain_pv", lambda *a: fits.append(1) or {"status": "kept"})
    for _ in range(2):
        retrain.retrain_if_due(site=SITE)
    assert fits == [1]


def test_a_model_of_the_current_method_waits_for_the_schedule(monkeypatch, tmp_path):
    _saved_model(monkeypatch, tmp_path, TARGET_METHOD)
    monkeypatch.setattr(retrain, "_audit_frame", lambda: pytest.fail("retrained off schedule"))
    retrain.retrain_if_due(site=SITE)


def test_a_model_of_the_previous_method_still_anchors_its_band_to_p50():
    """Until it is rebuilt, v1 must not fall back to the plain sort."""
    frame, bound = _frame()[:2]
    bundle = PvQuantileBundle.fit(frame, GEOMETRY, params=FAST, lower_bound=bound)
    current = bundle.predict(frame)
    bundle.target_method = "lower-bound-p10-p50-v1"
    pd.testing.assert_frame_equal(bundle.predict(frame), current)


def test_auto_ecmwf_bundle_trains_separately_and_checks_site(tmp_path, monkeypatch):
    audit, weather = _site_history()
    site = dict(SITE, inverter_set="first", open_meteo_model="auto")

    def history(opts, start):
        assert opts["open_meteo_model"] == "ecmwf"
        return weather

    monkeypatch.setattr(retrain, "_ensure_weather_history", history)
    p = retrain.pipeline
    folder = tmp_path / p.ECMWF_MODEL
    retrain._fit_ecmwf(folder, audit, site)
    inputs = p.pv_weather_frame(p.site_pv_geometry(site), weather, audit.index[:24], "_previous_day1")
    inputs.iloc[10, inputs.columns.get_loc("poa_forecast_kw")] = np.nan
    values = p._ecmwf_curve(folder, inputs, site, "first")
    assert values[10] is None and max(v for v in values if v is not None) > 0
    assert p._ecmwf_curve(folder, inputs, site, "second") is None
    assert p._ecmwf_curve(folder, inputs, dict(site, panel_kwp=2), "first") is None
    assert p._ecmwf_curve(folder, None, site, "first") is None
