"""The PV model sees where the sun is, so it can learn the hours an obstacle shades the array."""

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pvlib

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))

import emhass.pv_quantiles as pq  # noqa: E402
from emhass.pv_quantiles import (  # noqa: E402
    DEFAULT_FEATURES,
    LEGACY_FEATURES,
    PvGeometry,
    PvQuantileBundle,
    clear_sky_power_kw,
)

FAST = {"n_estimators": 30, "num_leaves": 7, "min_child_samples": 5}
GEOMETRY = PvGeometry(latitude=41.0, longitude=28.6, tilt_deg=35, azimuth_deg=210, kwp=7.0)


def _frame(days=10):
    index = pd.date_range("2026-06-01T00:30", periods=days * 24, freq="h", tz="UTC")
    clearsky = clear_sky_power_kw(GEOMETRY, index).to_numpy()
    return pd.DataFrame(
        {
            "pv_measured_kw": 0.7 * clearsky,
            "poa_forecast_kw": clearsky * 0.75,
            "cloud_cover_pct": 30.0,
            "temp_air_c": 20.0,
        },
        index=index,
    )


def test_features_carry_the_sun_position_of_each_hour():
    frame = _frame(days=1)
    features, _ = PvQuantileBundle(GEOMETRY, 1.2, 0.1, boosters={})._features(frame)
    sun = pvlib.solarposition.get_solarposition(frame.index, GEOMETRY.latitude, GEOMETRY.longitude)
    assert {"sun_elevation_deg", "sun_azimuth_deg", "hour_of_day"} <= set(DEFAULT_FEATURES)
    np.testing.assert_allclose(features["sun_elevation_deg"], sun["apparent_elevation"], atol=1e-6)
    np.testing.assert_allclose(features["sun_azimuth_deg"], sun["azimuth"], atol=1e-6)


def test_a_new_fit_uses_and_saves_the_current_features(tmp_path):
    bundle = PvQuantileBundle.fit(_frame(), GEOMETRY, params=FAST)
    assert bundle.features == DEFAULT_FEATURES
    assert bundle.boosters[0.5].n_features_in_ == len(DEFAULT_FEATURES)
    bundle.save(tmp_path)
    assert json.loads((tmp_path / "bundle.json").read_text())["features"] == list(DEFAULT_FEATURES)
    loaded = PvQuantileBundle.load(tmp_path)
    assert loaded.features == DEFAULT_FEATURES
    frame = _frame(days=1)
    np.testing.assert_allclose(loaded.predict(frame), bundle.predict(frame), atol=1e-9)


def test_a_model_saved_before_the_sun_features_still_predicts(tmp_path, monkeypatch):
    monkeypatch.setattr(pq, "DEFAULT_FEATURES", LEGACY_FEATURES)
    old = PvQuantileBundle.fit(_frame(), GEOMETRY, params=FAST)
    old.save(tmp_path)
    monkeypatch.undo()
    metadata = json.loads((tmp_path / "bundle.json").read_text())
    del metadata["features"]  # bundles written before 0.26.0 have no feature list
    (tmp_path / "bundle.json").write_text(json.dumps(metadata))
    loaded = PvQuantileBundle.load(tmp_path)
    assert loaded.features == LEGACY_FEATURES
    frame = _frame(days=1)
    np.testing.assert_allclose(loaded.predict(frame), old.predict(frame), atol=1e-9)
