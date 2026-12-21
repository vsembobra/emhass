"""Causality and fallback checks for the isolated V4 experiment."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon_emhass_shadow" / "tools"))
import v4_lab as lab  # noqa: E402


def test_cloud_damping_and_shadow_stay_in_band():
    t = pd.date_range("2026-05-01", periods=20, freq="D", tz="UTC")
    past = pd.DataFrame(
        {
            "az": 120,
            "el": 20,
            "date": t.date,
            "hour": 8,
            "loss": 0.4,
            "regime": 1,
            "target": 1.0,
            "P50": 1.0,
            "V3": 1.6,
        },
        index=t,
    )
    day = past.iloc[-2:].copy()
    day.index += pd.Timedelta(days=2)
    day["regime"] = [1, 2]
    day["az"] = [120, 135]
    day["low"], day["high"] = 0.95, 2.0
    out = lab.adjust(past, day)
    assert out.shade_kw.tolist() == [0.2, 0.0]
    assert out.V4.tolist() == [0.95, 1.6]
    assert lab.adjust(past.drop(columns="loss"), day).shade_kw.sum() == 0


def test_future_readings_do_not_change_the_forecast():
    index = pd.date_range("2026-05-01", periods=24 * 26, freq="h", tz="UTC")
    d = pd.DataFrame(
        {
            "date": index.date,
            "elevation": 30,
            "azimuth": 120,
            "cloud": 50,
            "low": 0.1,
            "high": 3.0,
            "physical": 2.0,
            "weather": 1.2,
            "P50": 1.0,
            "target": 1.3,
            "mppt": 1.1,
        },
        index=index,
    )
    site = {"latitude": 45, "longitude": 30, "time_zone": "UTC"}
    pair = pd.DataFrame({"actual": 1.3, "pv1_actual": 0.4, "pv2_actual": 0.9}, index=index)
    old = lab.replay(d, site, pair)
    assert old.active.iloc[-1]
    d.loc[index[-24] :, "target"] = 0
    pair.loc[index[-24] :, "pv1_actual"] = 1
    new = lab.replay(d, site, pair)
    np.testing.assert_allclose(new.V4, old.V4)
