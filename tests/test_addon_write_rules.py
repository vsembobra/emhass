"""What one run writes to the inverter's memory (pipeline.WriteRules)."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon_emhass_shadow" / "app"))

import main  # noqa: E402
import pipeline  # noqa: E402

from tests.test_addon_pipeline_run import (  # noqa: E402, F401
    _flag,
    _one_zone,
    _reset_zones,
    _zone_writes,
    fake_site,
)

PERIOD = "2026-12-18T06:00:00+00:00"


def _rules(**kwargs):
    base = {"due": frozenset({1}), "period": {1: PERIOD}}
    return pipeline.WriteRules(**{**base, **kwargs})


def _write(fake_site, current, target, rules, flags=()):  # noqa: F811
    ent, programs = _one_zone(fake_site, current)
    items, deferred = pipeline.write_targets(
        ent, programs, {1: target}, list(flags), 5, pipeline.options(), rules=rules
    )
    return [i.get("expected", i.get("error")) for i in items], deferred


def test_one_step_up_and_two_steps_down(fake_site):  # noqa: F811
    assert _write(fake_site, 40.0, 45, _rules()) == ([45.0], 0)
    assert _write(fake_site, 40.0, 35, _rules()) == ([], 0)  # one step down: not worth a write
    assert _write(fake_site, 40.0, 30, _rules()) == ([30.0], 0)


def test_a_zone_not_due_before_the_next_run_waits_silently(fake_site):  # noqa: F811
    assert _write(fake_site, 40.0, 60, _rules(due=frozenset())) == ([], 0)


def test_a_zone_written_for_its_period_moves_only_by_two_steps(fake_site):  # noqa: F811
    written = {1: (PERIOD, 40.0)}
    assert _write(fake_site, 40.0, 45, _rules(written=written)) == ([], 0)
    assert _write(fake_site, 40.0, 50, _rules(written=written)) == ([50.0], 0)
    # The next period starts afresh, and an inverter that lags is aligned.
    assert _write(fake_site, 40.0, 45, _rules(written={1: ("earlier", 40.0)})) == ([45.0], 0)
    assert _write(fake_site, 35.0, 40, _rules(written=written)) == ([40.0], 0)


def test_an_event_run_writes_only_the_reserve_and_the_calibration(fake_site):  # noqa: F811
    assert _write(fake_site, 40.0, 60, _rules(scheduled=False)) == ([], 1)
    assert _write(fake_site, 20.0, 45, _rules(scheduled=False, reserve={1: 40})) == ([45.0], 0)
    assert _write(fake_site, 40.0, 100, _rules(scheduled=False, urgent=frozenset({1}))) == ([100.0], 0)
    # The reserve and the calibration go out even for a zone not due yet.
    assert _write(fake_site, 20.0, 45, _rules(due=frozenset(), reserve={1: 40})) == ([45.0], 0)


def test_a_value_refused_twice_today_waits_for_tomorrow(fake_site):  # noqa: F811
    written, _ = _write(fake_site, 40.0, 60, _rules(exhausted=frozenset({(1, 60.0)})))
    assert len(written) == 1 and "дважды не принял 60%" in written[0]
    # The reserve and the calibration too: resending a refused value only wears the memory.
    written, _ = _write(fake_site, 20.0, 60, _rules(exhausted=frozenset({(1, 60.0)}), urgent=frozenset({1})))
    assert len(written) == 1 and "дважды не принял" in written[0]


def test_the_flag_that_lowers_a_zone_still_takes_it_down(fake_site):  # noqa: F811
    """Flag on over a stale 80 %: the lowering goes out under any rule."""
    assert _write(fake_site, 80.0, 75, _rules(), flags=[_flag("off")])[0] == ["on", 75.0]


def test_rules_due_zones_and_periods():
    tz = ZoneInfo("UTC")
    now = datetime(2026, 12, 18, 10, 30, tzinfo=UTC)
    starts = pd.date_range("2026-12-18 10:00", periods=24, freq="h", tz="UTC")
    programs = [
        {"n": 1, "from": "06:00", "soc_pct": 40.0},  # in effect
        {"n": 2, "from": "12:00", "soc_pct": 40.0},  # before the next run (12:30 + margin)
        {"n": 3, "from": "13:00", "soc_pct": 40.0},  # after it
        {"n": 4, "from": "22:00", "soc_pct": 40.0},
    ]
    windows = pipeline.optimize.zone_windows(programs, starts, tz)
    rules = pipeline.write_rules({}, windows, starts, tz, {"replan_minutes": 120}, now, {}, set(), True)
    assert rules.due == {1, 2}
    assert rules.period[1] == "2026-12-18T12:00:00+00:00"
    long = pipeline.write_rules({}, windows, starts, tz, {"replan_minutes": 600}, now, {}, set(), True)
    assert long.due == {1, 2, 3}  # the next run at 20:30 (+30 min) comes before 22:00


def test_record_writes_keeps_periods_retries_and_counts():
    tz = ZoneInfo("UTC")
    now = datetime(2026, 12, 18, 10, 30, tzinfo=UTC)
    rules = _rules()
    zone = {"n": 1, "label": "зона 1", "expected": 45.0, "sent": True}
    flag = {"n": 2, "label": "заряд из сети, зона 2", "expected": "on", "sent": True}
    state = pipeline.record_writes({}, [zone, flag], [zone], rules, now, tz)
    assert state["zones"] == {"1": {"period": PERIOD, "value": 45.0}}
    assert state["retries"]["counts"] == {"flag 2|on": 1}
    state = pipeline.record_writes(state, [flag], [], rules, now, tz)
    exhausted = pipeline.write_rules(state, {}, [], tz, {}, now, {}, set(), True).exhausted
    assert ("flag 2", "on") in exhausted
    assert pipeline.write_counts(state, now, tz) == {"today": 3, "week": 3}
    tomorrow = now + timedelta(days=1)
    assert pipeline.write_rules(state, {}, [], tz, {}, tomorrow, {}, set(), True).exhausted == frozenset()
    assert pipeline.write_counts(state, tomorrow, tz) == {"today": 0, "week": 3}


def test_a_second_run_does_not_rewrite_the_same_plan(fake_site):  # noqa: F811
    fake_site["setup"](apply_mode=True)
    pipeline.run()
    assert _zone_writes(fake_site)
    fake_site["services"].clear()
    report = pipeline.run()
    assert _zone_writes(fake_site) == []
    assert report["inverter_writes"]["today"] > 0


def test_an_event_run_holds_the_plan_back(fake_site):  # noqa: F811
    fake_site["setup"](apply_mode=True)
    _reset_zones(fake_site, "95")
    report = pipeline.run(scheduled=False)
    assert _zone_writes(fake_site) == []
    assert report["apply_deferred"]["count"] > 0
    assert "Внеплановый расчёт" in report["summary"]


def test_only_the_replan_schedule_is_a_scheduled_trigger():
    assert main.scheduled_reason("плановый пересчёт")
    assert main.scheduled_reason("ещё ни одного успешного расчёта")
    assert not main.scheduled_reason("сеть on -> off")
    assert not main.scheduled_reason("SOC 30% вне плана 50%")
    assert not main.scheduled_reason("отключение идёт — обновляю оценку")
