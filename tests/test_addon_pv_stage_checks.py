"""Every PV correction is judged on live data against the forecast before it."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import learning  # noqa: E402

NOW = datetime(2026, 6, 20, 18, 0, tzinfo=UTC)
HOURS = 6  # each logged run covers 10:00-15:59 UTC of its day


def _run(day: int, stages: list[tuple[str, bool, float]], raw=2.0) -> dict:
    """One run issued at 09:00 of ``NOW - day`` days with a flat raw band.

    ``stages`` lists (name, on, factor): each stage scales its input band.
    """
    issue = pd.Timestamp(NOW).floor("D") - pd.Timedelta(days=day) + pd.Timedelta(hours=9)
    starts = pd.date_range(issue + pd.Timedelta(hours=1), periods=HOURS, freq="h")
    flat = np.full(HOURS, raw)
    band = (flat * 0.75, flat, flat * 1.25)
    entry = learning.log_entry(issue, starts, (flat, flat, flat), "model", band, "model")
    record: dict = {}
    for name, on, factor in stages:
        band = learning.record_stage(record, name, on, band, tuple(v * factor for v in band))
    entry["pv_stages"] = record
    return entry


def _audit(actual=2.0, days=6, pv_filter="keep") -> pd.DataFrame:
    index = pd.date_range(
        pd.Timestamp(NOW).floor("D") - pd.Timedelta(days=days), pd.Timestamp(NOW), freq="h"
    )
    return pd.DataFrame(
        {
            "pv_measured_kw": actual,
            "pv_filter": pv_filter,
            "possible_pv_curtailment": False,
            "solar_elevation_deg": 40.0,
        },
        index=index,
    )


def test_a_stage_is_applied_only_when_on_and_logged_only_when_it_changes_something():
    band = (np.array([1.0]), np.array([2.0]), np.array([3.0]))
    record: dict = {}
    assert learning.record_stage(record, "nowcast", False, band, tuple(v * 0.5 for v in band))[1][0] == 2.0
    assert record["nowcast"] == {"on": False, "p10": [0.5], "p50": [1.0], "p90": [1.5]}
    assert learning.record_stage(record, "nowcast", True, band, tuple(v * 0.5 for v in band))[1][0] == 1.0
    learning.record_stage(record, "snow", True, band, band)
    assert record["snow"] == {"on": True}


def test_a_correction_that_worsens_the_forecast_is_switched_off():
    log = [_run(day, [("nowcast", True, 0.5)]) for day in range(1, 6)]
    checks = learning.stage_checks(log, _audit(actual=2.0), NOW, {})
    assert checks["nowcast"]["status"] == "harms"
    assert checks["nowcast"]["on"] is False
    assert checks["nowcast"]["change"] > 0.02


def test_a_correction_that_helps_stays_on():
    log = [_run(day, [("nowcast", True, 0.5)]) for day in range(1, 6)]
    checks = learning.stage_checks(log, _audit(actual=1.0), NOW, {})
    assert checks["nowcast"]["status"] == "helps"
    assert checks["nowcast"]["on"] is True
    assert checks["nowcast"]["change"] < 0


def test_little_evidence_keeps_the_previous_decision():
    log = [_run(1, [("nowcast", True, 0.5)])]
    assert learning.stage_checks(log, _audit(actual=2.0), NOW, {})["nowcast"]["on"] is True
    previous = {"nowcast": {"on": False}}
    checks = learning.stage_checks(log, _audit(actual=1.0), NOW, previous)
    assert checks["nowcast"]["status"] == "collecting"
    assert checks["nowcast"]["on"] is False


def test_a_switched_off_correction_is_judged_on_what_it_would_have_done():
    # Off for the whole window, but its logged shadow would have helped: back on.
    log = [_run(day, [("nowcast", False, 0.5)]) for day in range(1, 6)]
    checks = learning.stage_checks(log, _audit(actual=1.0), NOW, {"nowcast": {"on": False}})
    assert checks["nowcast"]["on"] is True


def test_switching_back_needs_a_clear_gain_and_switching_off_a_clear_loss():
    # About 1 % worse: a correction in use stays on, a switched-off one stays off.
    log = [_run(day, [("nowcast", True, 0.999)]) for day in range(1, 6)]
    audit = _audit(actual=2.0)
    assert learning.stage_checks(log, audit, NOW, {"nowcast": {"on": True}})["nowcast"]["on"] is True
    assert learning.stage_checks(log, audit, NOW, {"nowcast": {"on": False}})["nowcast"]["on"] is False


def test_a_stage_is_compared_with_the_forecast_it_actually_received():
    # The calibration was off: the nowcast's input is the raw band, not the
    # calibration's unused candidate.
    log = [_run(day, [("calibration", False, 2.0), ("nowcast", True, 0.5)]) for day in range(1, 6)]
    actual = learning.stage_actual(_audit()).dropna()
    actual.index = pd.DatetimeIndex(actual.index).tz_convert(UTC)
    pairs = learning.stage_pairs(log, actual, "nowcast", NOW - timedelta(days=14))
    assert set(pairs["before_p50"]) == {2.0}
    assert set(pairs["after_p50"]) == {1.0}


def test_snow_covered_hours_judge_the_snow_closure():
    # Covered hours leave the PV targets, but they are what the closure is for.
    log = [_run(day, [("snow", True, 0.0)]) for day in range(1, 6)]
    checks = learning.stage_checks(log, _audit(actual=0.0, pv_filter="snow_cover"), NOW, {})
    assert checks["snow"]["status"] == "helps"
    assert checks["snow"]["on"] is True


def test_runs_logged_before_the_checks_are_ignored():
    old = _run(1, [])
    del old["pv_stages"]
    checks = learning.stage_checks([old], _audit(), NOW, {})
    assert checks["calibration"] == {"on": True, "status": "collecting", "hours": 0, "days": 0}


def test_a_change_that_is_not_steady_does_not_count():
    hours = pd.date_range("2026-06-01 10:00", periods=8, freq="h", tz=UTC)
    # Worse on average, but up and down from hour to hour: not steady.
    assert learning.steady_t([0.5, -0.4, 0.6, -0.3, 0.4, -0.5, 0.7, -0.2], hours) < learning.STEADY_T
    # Worse in every hour: steady.
    assert learning.steady_t([0.5, 0.4, 0.6, 0.3, 0.4, 0.5, 0.7, 0.2], hours) > learning.STEADY_T
    # Two runs forecasting the same hour count as one hour.
    assert learning.steady_t([0.5, 0.5], [hours[0], hours[0]]) == 0.0


def test_one_bad_day_does_not_switch_off_a_correction():
    # Four days the nowcast helped (actual 1.35), one day it was badly wrong
    # (actual 9.0) — worse on average over the window, yet not steadily.
    log = [_run(day, [("nowcast", True, 0.5)]) for day in range(1, 6)]
    audit = _audit(actual=1.35)
    bad_day = pd.Timestamp(NOW).floor("D") - pd.Timedelta(days=1)
    audit.loc[(audit.index >= bad_day) & (audit.index < bad_day + pd.Timedelta(days=1)), "pv_measured_kw"] = 9.0
    checks = learning.stage_checks(log, audit, NOW, {})
    assert checks["nowcast"]["change"] > learning.CHECK_OFF_ABOVE
    assert checks["nowcast"]["on"] is True
    assert checks["nowcast"]["status"] == "neutral"


def test_snow_covered_hours_do_not_judge_the_other_corrections():
    log = [_run(day, [("nowcast", True, 0.5)]) for day in range(1, 6)]
    checks = learning.stage_checks(log, _audit(actual=0.0, pv_filter="snow_cover"), NOW, {})
    assert checks["nowcast"]["status"] == "collecting"
    assert checks["nowcast"]["hours"] == 0
