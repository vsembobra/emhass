"""Priorities, flexible-load windows, autonomy and published sensors."""

import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import deferrable  # noqa: E402
import pipeline  # noqa: E402
import policy  # noqa: E402

UTC = ZoneInfo("UTC")
STARTS = pd.date_range("2026-06-21 00:00", periods=24, freq="h", tz="UTC")


def test_priority_maps_reserve_quantile_and_margins():
    assert policy.priority({"priority_mode": "resilience"})["reserve_quantile"] == 0.95
    assert policy.priority({})["reserve_quantile"] == 0.9
    assert policy.priority({"priority_mode": "nonsense"}) == policy.PRIORITIES["balanced"]
    assert policy.priority({"priority_mode": "resilience"})["margins_h"] == (1.0, 2.0)
    assert policy.default_margin({"priority_mode": "resilience"}) == 1.0
    assert policy.default_margin({}) == 0.0
    assert policy.default_margin({"priority_mode": "economy"}) == 0.0


def test_priority_moves_only_the_sun_scenario():
    # The load scenario stays the median in every mode: its spread is too
    # narrow to swing the night charge the way the sun's does.
    assert policy.priority({"priority_mode": "economy"})["forecast"] == {
        "pv": "p90",
        "load": "p50",
    }
    assert policy.priority({"priority_mode": "resilience"})["forecast"] == {
        "pv": "p10",
        "load": "p50",
    }
    assert policy.priority({})["forecast"] == {"pv": "p50", "load": "p50"}


class Event:
    def __init__(self, start, end, source="measured"):
        self.start, self.end, self.source, self.interrupted = start, end, source, False


NOW = pd.Timestamp("2026-11-20 12:00", tz="UTC").to_pydatetime()


def test_outage_regime_series_and_quiet():
    recent = Event(NOW - pd.Timedelta(days=3, hours=3), NOW - pd.Timedelta(days=3))
    old = Event(NOW - pd.Timedelta(days=20, hours=3), NOW - pd.Timedelta(days=20))
    live = policy.outage_regime([old, recent], NOW, 14.0)
    assert live["active"] and live["events_in_window"] == 1
    assert live["days_since_last"] == pytest.approx(3.0)
    quiet = policy.outage_regime([old], NOW, 14.0)
    assert not quiet["active"] and quiet["days_since_last"] == pytest.approx(20.0)
    assert not policy.outage_regime([], NOW, 14.0)["active"]


def test_open_outage_keeps_the_series_live_and_scheduled_ones_do_not_count():
    open_now = Event(NOW - pd.Timedelta(hours=1), None)
    assert policy.outage_regime([open_now], NOW, 14.0)["active"]
    announced = Event(NOW + pd.Timedelta(days=1), NOW + pd.Timedelta(days=1, hours=2), "scheduled")
    assert not policy.outage_regime([announced], NOW, 14.0)["active"]


def test_memory_days_option():
    assert policy.memory_days({}) == 14.0
    assert policy.memory_days({"outage_memory_days": 7}) == 7.0
    assert policy.memory_days({"outage_memory_days": "x"}) == 14.0


def _sun():
    surplus = np.zeros(24)
    surplus[9:16] = 2.0
    curtail = np.zeros(24)
    curtail[12:14] = 3.0  # battery full by noon
    return curtail, surplus


def test_flexible_load_lands_on_curtailed_hours():
    curtail, surplus = _sun()
    (rec,) = deferrable.recommend(
        [{"name": "Бойлер", "power_kw": 2.0, "hours": 2}], STARTS, UTC, curtail, surplus
    )
    assert (rec["start_local"], rec["end_local"]) == ("12:00", "14:00")
    assert rec["free_solar_kwh"] == 4.0 and rec["sunny"]
    assert rec["slug"] == "boyler"  # cyrillic is transliterated into the entity id


def test_flexible_loads_get_distinct_sensor_ids():
    zeros = np.zeros(24)
    recs = deferrable.recommend(
        [{"name": n, "power_kw": 1.0, "hours": 1} for n in ("Бойлер", "Стиралка", "Бойлер", "!!!")],
        STARTS, UTC, zeros, zeros,
    )
    assert [r["slug"] for r in recs] == ["boyler", "stiralka", "boyler_2", "load"]


def test_flexible_load_must_finish_inside_its_window():
    zeros = np.zeros(24)
    (rec,) = deferrable.recommend(
        [{"name": "Washer", "power_kw": 1.0, "hours": 1.5, "window": "09:00-10:15"}],
        STARTS, UTC, zeros, zeros,
    )
    assert rec["start_local"] is None  # 09:00–10:30 would overrun the window
    (rec,) = deferrable.recommend(
        [{"name": "Washer", "power_kw": 1.0, "hours": 1.5, "window": "22:00-00:30"}],
        STARTS, UTC, zeros, zeros,
    )
    assert rec["start_local"] == "22:00"  # 22:00–23:30 fits a window ending after midnight


def test_curtailed_sun_is_not_counted_twice():
    surplus = np.zeros(24)
    curtail = np.zeros(24)
    surplus[12], curtail[12] = 2.0, 2.0  # all of the 2 kW surplus would be curtailed
    (rec,) = deferrable.recommend(
        [{"name": "Heater", "power_kw": 4.0, "hours": 1}], STARTS, UTC, curtail, surplus
    )
    assert rec["start_local"] == "12:00"
    assert rec["free_solar_kwh"] == 2.0 and rec["surplus_solar_kwh"] == 0.0
    assert rec["solar_share"] == 0.5


def test_flexible_load_respects_its_window_and_partial_hours():
    curtail, surplus = _sun()
    (rec,) = deferrable.recommend(
        [{"name": "Washer", "power_kw": 1.0, "hours": 1.5, "window": "08:00-12:00"}],
        STARTS,
        UTC,
        curtail,
        surplus,
    )
    assert rec["start_local"] == "09:00" and rec["end_local"] == "10:30"
    assert rec["energy_kwh"] == 1.5 and rec["surplus_solar_kwh"] == 1.5


def test_no_sun_and_impossible_window():
    zeros = np.zeros(24)
    recs = deferrable.recommend(
        [
            {"name": "Pump", "power_kw": 1.0, "hours": 1},
            {"name": "Long", "power_kw": 1.0, "hours": 5, "window": "10:00-12:00"},
        ],
        STARTS,
        UTC,
        zeros,
        zeros,
    )
    assert recs[0]["start_local"] == "00:00" and not recs[0]["sunny"]
    assert recs[1]["start_local"] is None


def test_window_wraps_midnight():
    zeros = np.zeros(24)
    (rec,) = deferrable.recommend(
        [{"name": "Night", "power_kw": 1.0, "hours": 2, "window": "23:00-03:00"}],
        STARTS,
        UTC,
        zeros,
        zeros,
    )
    assert rec["start_local"] == "00:00"


def test_autonomy_hours():
    assert pipeline.autonomy(0.6, 0.1, 30.0, 0.95, 1.0) == pytest.approx(14.25)
    assert pipeline.autonomy(0.05, 0.1, 30.0, 0.95, 1.0) == 0.0
    assert pipeline.autonomy(0.6, 0.1, 30.0, 0.95, 0.0) is None


def test_reserve_line_with_the_first_outage_still_open():
    """The first outage is still going: no ended one to count days from."""
    from types import SimpleNamespace

    regime = policy.outage_regime([Event(NOW - pd.Timedelta(hours=1), None)], NOW, 14.0)
    assert regime["active"] and regime["days_since_last"] is None
    plan = SimpleNamespace(reserve_kwh=5.0, critical_load_kw=0.5, duration_hours=10.0)
    line = pipeline._reserve_line(regime, plan, 0.0, None, 0.0)
    assert line.startswith("• Серия отключений идёт (отключение идёт сейчас): резерв 5.0 кВт·ч")
