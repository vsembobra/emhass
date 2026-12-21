"""V5 must never train on the day it is predicting."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon_emhass_shadow" / "tools"))
import v5_lab as lab  # noqa: E402


def inputs():
    t = pd.date_range("2026-05-01", periods=24 * 30, tz="UTC", freq="h")
    return pd.DataFrame(
        {
            "date": t.date,
            "hour": t.hour,
            "cloud": np.where(t.hour < 11, 10, 90),
            "clear": 5.0,
            "target": np.where(t.hour < 11, 3.5, 2.5),
            "active": True,
            "V3": 3.0,
            "ecmwf": 2.0,
            "V3_ECMWF": 2.5,
        },
        index=t,
    )


def test_day_ahead_is_causal_and_bounded():
    d = inputs()
    first = lab.replay(d)
    assert first.weight_v3.iloc[0] == 0.5
    assert first.weight_v3.iloc[-16] > first.weight_v3.iloc[-9]
    assert first.V5.between(d.ecmwf, d.V3).all()
    d.loc[d.index[-24] :, "target"] = 0
    pd.testing.assert_series_equal(first.V5, lab.replay(d).V5)


def test_noon_never_sees_future_or_overwrites_morning():
    d = inputs()
    d["target"] = 4.0
    first = lab.replay(d)
    assert first.V5_noon.iloc[-8] > first.V5.iloc[-8]
    assert (first.V5_noon[d.hour < 12] == first.V5[d.hour < 12]).all()
    d.loc[d.index[-13] :, "target"] = 0
    pd.testing.assert_series_equal(first.V5_noon, lab.replay(d).V5_noon)
    d.loc[d.index[-24] :, "target"] = np.nan
    last = lab.replay(d).tail(24)
    assert (last.V5_noon == last.V5).all()
