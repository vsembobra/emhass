"""Forecast ensembles only learn from closed hours before the decision."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon_emhass_shadow" / "tools"))
import ensemble_lab as lab  # noqa: E402


def test_windows_and_cold_start():
    assert lab.recency(np.array([1, 8, 40, 120, 400])) == pytest.approx(
        [0.15 + 0.15 + 0.35 / 3 + 0.05, 0.15 + 0.35 / 3 + 0.05, 0.35 / 3 + 0.05, 0.05, 0]
    )
    day = pd.DataFrame({"P50": [1.0, 2.0]})
    for curve in lab.blend(pd.DataFrame(), day):
        np.testing.assert_allclose(curve, day.P50)


def test_future_targets_do_not_change_the_current_plan():
    index = pd.date_range("2026-06-01", periods=24 * 24, freq="h", tz="UTC")
    frame = pd.DataFrame(
        {
            "P50": 2.0,
            "weather": 2.1,
            "physical": 2.7,
            "mppt": 1.7,
            "clear": 3.0,
            "low": 1.8,
            "high": 2.2,
            "elevation": 30.0,
            "cloud": 20.0,
            "azimuth": 140.0,
            "target": 1.7,
        },
        index=index,
    )
    out = lab.compare(frame, "UTC", 7)
    frame.loc[index[-24] :, "target"] = 4
    changed = lab.compare(frame, "UTC", 7)
    pd.testing.assert_frame_equal(out[lab.NAMES], changed[lab.NAMES])
    assert out[lab.NAMES].min().min() >= 1.8
    assert out[lab.NAMES].max().max() <= 2.2
    assert out.iloc[-1].V3 < 2


def test_terminal_energy_credited():
    table = pd.DataFrame(
        {
            "model": ["P50", "V3"],
            "cost": [10.0, 11.0],
            "initial": 0.5,
            "end": [0.5, 0.6],
            "target": 0.6,
            "soc_07": 60.0,
            "unmet": 0.0,
            "below": 0.0,
            "cheap": 0.0,
            "peak": 0.0,
            "spill": 0.0,
            "night_charge": 0.0,
            "outage": 0.0,
        }
    )
    totals = lab.energy_summary(
        table, {"capacity_kwh": 10, "charge_efficiency": 1, "tariff_cheap_price": 1}
    )
    assert totals.equivalent_cost.tolist() == pytest.approx([10, 10])


def test_live_v3_optional_sources_bounds_and_matched_hours():
    site = {"latitude": 45, "longitude": 30}
    start = pd.Timestamp("2026-05-01T05:00Z")

    def entry(issue):
        return {
            "issue_utc": issue.isoformat(),
            "starts_utc": [t.isoformat() for t in pd.date_range(issue, periods=26, freq="h")],
            "pv": {"p50": [1.0] * 26},
            "physical_kw": [2.0] * 26,
            "cloud_pct": [50.0] * 26,
            "baseline_kw": [1.1] * 26,
            "solcast": {"p50": [1.9] * 26},
            "shadow_mppt": [1.8] * 26,
            "mppt_key": "old",
        }

    log = [entry(t) for t in pd.date_range(start, periods=22)]
    current = entry(start + pd.Timedelta(days=22))
    actual = pd.Series(2.0, index=pd.date_range(start, periods=24 * 24, freq="h"))
    actual.loc[~actual.index.hour.isin(range(10, 16))] = np.nan
    current.pop("solcast")
    current["mppt_key"] = "new"

    def run(history):
        return lab.ensemble_v3.apply(
            history, current, actual, [1.1] * 26, [0.0] * 26, [1.8] * 26, site
        )

    assert run(log[:20])[0] == [1.1] * 26
    values, paired, summary = run(log)
    assert values[:5] == [1.1] * 5 and values[25] == 1.1
    assert values[5:11] == [1.8] * 6
    assert max(values) <= 1.8
    assert paired[5] == 1.1 and paired[4] is None
    assert summary["ahead"]["inputs"] == []
    assert summary["ahead"]["compared"] == 0
    current["solcast"] = {"p50": [None] * 5 + [1.9, float("nan")]}
    log[-1].update(pv_p50_used=values, v3_reference_kw=paired)
    actual.loc[current["issue_utc"] :] = 1000
    result, _, summary = run([*log, log[-1], current])
    assert result[6:] == values[6:]
    assert summary["ahead"]["inputs"] == ["solcast"]
    assert summary["ahead"]["compared"] == 6
    assert summary["ahead"]["previous"] == 900
    assert summary["ahead"]["used"] == 200
    for row in log:
        row.pop("solcast")
    assert run(log)[2]["ahead"]["inputs"] == []


def test_ecmwf_blend_scores_only_matched_issued_hours_and_handles_gaps():
    now = pd.Timestamp("2026-06-01T00:00Z")

    def entry(t):
        return {
            "issue_utc": t.isoformat(),
            "starts_utc": [h.isoformat() for h in pd.date_range(t, periods=26, freq="h")],
            "pv": {"p50": [1.0] * 26},
            "baseline_kw": [1.0] * 26,
            "v3_kw": [1.0] * 26,
            "ecmwf_kw": [2.0] * 26,
            "pv_p50_used": [1.5] * 26,
        }

    history = [entry(now - pd.Timedelta(days=i)) for i in range(1, 9)]
    actual = pd.Series(2.0, index=pd.date_range(now - 8 * lab.DAY, now, freq="h"))
    actual.loc[now] = 999
    today = entry(now)
    v3 = [1.0] * 26

    def blend(log, source):
        today["ecmwf_kw"] = source
        _, _, report = lab.ensemble_v3.apply(
            log, today, actual, v3, [0] * 26, [1.8] * 26, {"latitude": 45, "longitude": 30}
        )
        plan, pure = lab.ensemble_v3.blend_ecmwf(
            today, v3, [None] + [1.0] * 24 + [None], [0] * 26, [1.8] * 26, report
        )
        assert pure[0] is None and pure[25] is None and pure[1:25] == v3[1:25]
        return plan, report["ahead"]["hybrid"]

    assert blend([], None)[0] == v3
    source = [2.0, None, float("nan"), 0, 1.5, 2.0]
    cold, _ = blend(history[:1], source)
    assert cold[:7] == [1.0, 1.0, 1.0, 0.5, 1.25, 1.5, 1.0]
    history[0]["ecmwf_kw"][5] = None
    warm, info = blend(history + [today, history[0]], source)
    assert info["compared"] == 8 * 20 - 2
    assert info["weight"] == pytest.approx(1.05**2 / (1.05**2 + 0.05**2))
    assert info["v3"] == 1000 and info["used"] == 500
    assert warm[5] == 1.8 and warm[6:] == v3[6:]
