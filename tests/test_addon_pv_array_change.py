"""More panels on the roof reach the PV model.

The model learns measured power over the clear-sky power of the configured
array. A site that doubled its array kept a year of the old ratio in its
training data and forecast about half of what the panels gave. A step up
above anything the site produced before marks the new array; training then
starts there. Snow and thaw only return to a level already seen.
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import retrain  # noqa: E402

from emhass.pv_quantiles import TARGET_METHOD, PvGeometry, clear_sky_power_kw  # noqa: E402

TZ = "Europe/Simferopol"
GEOMETRY = PvGeometry(45.0, 34.0, 45.0, 175.0, 10.0)
START = pd.Timestamp("2026-06-01", tz=TZ)


def _audit(levels):
    """One row per hour; day d gives levels[d] x clear sky when clear (every
    third day) and a quarter of that otherwise."""
    index = pd.date_range(START, periods=24 * len(levels), freq="h").tz_convert("UTC")
    clearsky = clear_sky_power_kw(GEOMETRY, index + pd.Timedelta(minutes=30)).to_numpy()
    day = np.arange(len(index)) // 24
    level = np.asarray(levels)[day] * np.where(day % 3 == 0, 1.0, 0.25)
    return pd.DataFrame(
        {
            "pv_measured_kw": level * clearsky,
            "pv_filter": np.where(clearsky > 0.05, "keep", "outside_daylight"),
        },
        index=index,
    )


def test_a_bigger_array_is_found_on_the_day_it_started():
    audit = _audit([0.6] * 90 + [1.1] * 30)
    assert retrain.pv_array_grew(audit, GEOMETRY, TZ) == (START + pd.DateOffset(days=90)).tz_convert(
        "UTC"
    )


def test_snow_and_thaw_are_not_a_new_array():
    audit = _audit([0.6] * 60 + [0.1] * 30 + [0.6] * 30)
    assert retrain.pv_array_grew(audit, GEOMETRY, TZ) is None


def test_a_dull_first_weeks_are_not_a_smaller_old_array():
    # A history that starts in an overcast spell has a low level only
    # because no clear day was seen yet: the first sunny day is no step.
    assert retrain.pv_array_grew(_audit([0.1] * 10 + [0.6] * 60), GEOMETRY, TZ) is None


def test_a_steady_site_has_no_change():
    assert retrain.pv_array_grew(_audit([0.7] * 120), GEOMETRY, TZ) is None


def test_too_few_days_after_the_step_wait():
    assert retrain.pv_array_grew(_audit([0.6] * 90 + [1.1] * 5), GEOMETRY, TZ) is None


def _site_frame():
    audit = _audit([0.6] * 90 + [1.1] * 30)
    audit["soc_mean"] = 0.5
    audit["export_kwh"] = 0.0
    audit["battery_power_kw_raw_sign"] = -1.0
    audit["grid_power_kw_raw_sign"] = 0.0
    weather = pd.DataFrame(
        {
            "shortwave_radiation_previous_day1": 600.0,
            "direct_normal_irradiance_previous_day1": 500.0,
            "diffuse_radiation_previous_day1": 100.0,
            "cloud_cover_previous_day1": 20.0,
            "temperature_2m_previous_day1": 10.0,
        },
        index=audit.index.append(audit.index[-1:] + pd.Timedelta(hours=1)),
    )
    return audit, weather


SITE = {
    "latitude": 45.0,
    "longitude": 34.0,
    "panel_tilt_deg": 45.0,
    "panel_azimuth_deg": 175.0,
    "panel_kwp": 10.0,
    "max_charge_kw": 6.0,
    "time_zone": TZ,
}
STEP = (START + pd.DateOffset(days=90)).tz_convert("UTC")


class _Champion:
    geometry = GEOMETRY
    ratio_max = 1.2
    min_clearsky_kw = 0.1
    target_method = TARGET_METHOD

    def __init__(self, trained_from, trained_until):
        self.trained_from = trained_from.isoformat()
        self.trained_until = trained_until.isoformat()


def _capture_fit(monkeypatch):
    captured = {}

    def fake_fit(frame, geometry, **kwargs):
        captured["first"] = frame.index[0]
        captured["first_target"] = frame["pv_measured_kw"].dropna().index.min()
        raise RuntimeError("stop after capture")

    monkeypatch.setattr(retrain.PvQuantileBundle, "fit", fake_fit)
    return captured


def test_training_starts_where_the_new_array_does(monkeypatch, tmp_path):
    monkeypatch.setattr(retrain, "MODELS", tmp_path)
    audit, weather = _site_frame()
    monkeypatch.setattr(retrain, "_try_load", lambda loader, path: None)
    captured = _capture_fit(monkeypatch)
    with pytest.raises(RuntimeError, match="stop after capture"):
        retrain._retrain_pv(audit, SITE, weather)
    # Old rows are gone, not only masked: the rebuilt model's trained_from
    # then marks the new array.
    assert captured["first"] >= STEP and captured["first_target"] >= STEP


def test_a_champion_of_the_old_array_is_rebuilt_not_kept(monkeypatch, tmp_path):
    # Trained an hour ago on everything: no fresh hours to duel on, which
    # used to keep the old-array model for good.
    monkeypatch.setattr(retrain, "MODELS", tmp_path)
    audit, weather = _site_frame()
    champion = _Champion(audit.index[0], audit.index[-1])
    monkeypatch.setattr(retrain, "_try_load", lambda loader, path: champion)
    captured = _capture_fit(monkeypatch)
    with pytest.raises(RuntimeError, match="stop after capture"):
        retrain._retrain_pv(audit, SITE, weather)
    assert captured["first"] >= STEP


def test_a_champion_built_on_the_new_array_is_kept(monkeypatch, tmp_path):
    monkeypatch.setattr(retrain, "MODELS", tmp_path)
    audit, weather = _site_frame()
    champion = _Champion(STEP, audit.index[-1])
    monkeypatch.setattr(retrain, "_try_load", lambda loader, path: champion)
    result = retrain._retrain_pv(audit, SITE, weather)
    assert result["status"] == "kept" and result["array_grew_from"] == STEP.isoformat()
