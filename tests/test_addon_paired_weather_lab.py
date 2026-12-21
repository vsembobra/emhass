"""Weather features must preserve provider identity and UTC issue alignment."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon_emhass_shadow" / "tools"))
import paired_weather_lab as lab  # noqa: E402


def test_missing_fields_use_only_same_hour_auto():
    index = pd.date_range("2026-10-25", periods=3, freq="h", tz="UTC")
    auto = pd.DataFrame({"cloud": [10, 20, 30], "temp": [3, 4, 5]}, index=index)
    other = pd.DataFrame(
        {"cloud": [80, 90], "temp": [np.nan, 2]}, index=index[1:].tz_convert("Europe/Berlin")
    )
    base, second = lab.inputs(auto, other)
    assert second.cloud.tolist() == [10, 80, 90]
    assert second.temp.tolist() == [3, 4, 2]
    assert base.cloud.tolist() == [10, 20, 30]


def test_features_separate_providers_and_ignore_target():
    index = pd.date_range("2026-06-01T08:00Z", periods=4, freq="h")
    geo = lab.lab.p.PvGeometry(45, 30, 30, 180, 7)
    auto = pd.DataFrame(
        {
            "shortwave_radiation": 500.0,
            "direct_normal_irradiance": 400.0,
            "diffuse_radiation": 100.0,
            "cloud_cover": 20.0,
            "temperature_2m": 25.0,
        },
        index=index,
    )
    second = auto.assign(direct_normal_irradiance=[60.0, 90.0, 120.0, 150.0], cloud_cover=80.0)
    data = lab.paired_frame(
        geo, auto.add_suffix("_previous_day1"), second.add_suffix("_previous_day1"), index[:-1]
    )
    model = lab.PairedBundle(geo, 1.2, 0.1, {})
    features, _ = model._features(data)
    assert features.direct_normal_irradiance.tolist() == [400.0] * 3
    assert features.ecmwf_direct_normal_irradiance.tolist() == [90.0, 120.0, 150.0]
    assert features.ecmwf_cloud_cover_pct.tolist() == [80.0] * 3
    assert "pv_measured_kw" not in model.features
    assert set(model.features) == set(features)
    changed, _ = model._features(data.assign(pv_measured_kw=1000))
    pd.testing.assert_frame_equal(features[list(model.features)], changed[list(model.features)])
