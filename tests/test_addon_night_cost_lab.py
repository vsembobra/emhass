"""Historical errors and the cost of unused night charge in the offline lab."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon_emhass_shadow" / "tools"))
import night_cost_lab as lab  # noqa: E402


def test_only_closed_well_covered_days_in_window():
    t = pd.date_range("2026-01-01", periods=96, freq="h", tz="UTC")
    d = pd.DataFrame(
        {
            "date": t.date,
            "active": True,
            "elevation": 20,
            "low": 1.0,
            "V3": 2.0,
            "high": 4.0,
            "target": 1.5,
        },
        index=t,
    )
    d.loc[t[24:33], "target"] = np.nan
    d.loc[t[48:72], "target"] = 3.0
    fc = {"pv_p50_used": [2.0], "pv_p10_used": [1.0], "pv_p90_used": [4.0]}
    before = lab.samples(lab.daily_errors(d), t[72], fc)
    np.testing.assert_allclose(before, [[1.5], [3.0]])
    d.loc[t[72] :, "target"] = 100
    np.testing.assert_allclose(lab.samples(lab.daily_errors(d), t[72], fc), before)
    assert not len(lab.samples(lab.daily_errors(d), t[72] + 46 * lab.v4_lab.DAY, fc))


def test_cheap_charge_has_value_only_if_used_or_retained():
    battery = lab.plan.Battery(10, 0, 1, 5, 10, 1, 1, export_limit_kw=0)
    times = pd.date_range("2026-01-01", periods=2, freq="h", tz="UTC")

    def score(charge, pv, load):
        return lab.cost(
            battery, 0.5, [(1, charge), (0, False)], times, [1, 2], [0, load], [0, pv], 1
        )

    assert score(True, 0, 0) == pytest.approx(score(False, 0, 0))
    assert score(True, 5, 0) > score(False, 5, 0)
    assert score(True, 0, 5) == pytest.approx(score(False, 0, 5))
    assert score(True, 0, 8) < score(False, 0, 8)
