"""A diagnostic must never change the forecast used by the planner."""

import sys
from pathlib import Path

import pandas as pd
import pytest

ADDON = Path(__file__).resolve().parents[1] / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import charts  # noqa: E402
import pv_daily  # noqa: E402

SITE = {"latitude": 45, "longitude": 0}
FIRST = pd.Timestamp("2026-03-23", tz="Europe/London")


def sample(day, level=1):
    issue = charts.sun_cutoff(day, SITE) - pd.Timedelta(hours=1)
    hours = pd.date_range(issue, periods=48, freq="h")
    return {
        "issue_utc": issue.isoformat(),
        "starts_utc": [h.isoformat() for h in hours],
        "pv_p50_used": [level * float(9 <= h.hour < 15) for h in hours],
    }


def observe(log, audit, day, blocked=False):
    entry = sample(day)
    values = entry["pv_p50_used"].copy()
    info = pv_daily.observe(
        log, entry, audit, SITE, FIRST.tz, values, [0] * 48, [1.2] * 48, blocked
    )
    assert values == entry["pv_p50_used"]
    return info


def history():
    days = pd.date_range(FIRST, periods=9)
    hours = pd.date_range(FIRST, days[-1], inclusive="left", freq="h")
    audit = pd.DataFrame(
        {"pv_measured_kw": [2.0 * (9 <= h.hour < 15) for h in hours], "pv_filter": "keep"},
        index=hours,
    )
    return audit, days


def test_shadow_only_on_completed_local_days_with_prior_forecast():
    audit, days = history()
    log = []
    for day in days:
        info = observe(log, audit, day)
        entry = sample(day)
        entry["source_summary"] = {"daily": info}
        log.extend(
            [
                sample(day, 7),
                entry,
                dict(sample(day, 4), issue_utc=charts.sun_cutoff(day, SITE).isoformat()),
            ]
        )
    assert info["days"] == 8
    assert info["bias_pct"] == -50
    assert info["mae_kwh"] == 6
    assert info["trial"]["kwh"] == pytest.approx(7.2)
    assert info["shadow_days"] == 1
    assert info["shadow_mae_kwh"] == 4.8
    assert info["paired_mae_kwh"] == 6
    assert observe(log, audit, days[-1], True)["trial"] is None
    assert observe(log, audit, days[-1] + pd.DateOffset(days=16))["days"] == 0


def test_limited_hours_prove_only_a_lower_bound_and_incomplete_days_are_excluded():
    audit, days = history()
    audit["pv_measured_kw"] = audit.pv_measured_kw.astype("Float64")
    audit.loc[FIRST + pd.Timedelta(hours=12), "pv_measured_kw"] = pd.NA
    for i, flag in enumerate(["possible_curtailment", "snow_cover", "inverter_set"], 1):
        audit.loc[days[i] + pd.Timedelta(hours=12), "pv_filter"] = flag
    log = [sample(d) for d in days]
    log[4]["pv_p50_used"][10] = None
    log[5]["pv_p50_used"] = []
    info = observe(log, audit, days[-1])
    assert info["days"] == 2 and info["limited_days"] == 1
    assert info["limited_hours"] == 1 and info["limited_min_kwh"] == 1
    assert info["limited_day_min_kwh"] == 6
    assert info["trial"] is None
    log[1] = sample(days[1], 3)
    assert observe(log, audit, days[-1])["limited_min_kwh"] == 0


def test_no_data_no_fake_accuracy():
    info = observe([], pd.DataFrame(), FIRST)
    assert info["days"] == 0 and info["mae_kwh"] is None and info["bias_pct"] is None
