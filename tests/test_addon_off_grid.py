"""The grid down and the owner living off-grid: no inverter writes, no reserve
inflated by a breaker switched off for days, one grid replan an hour."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon_emhass_shadow" / "app"))

import main  # noqa: E402
import pipeline  # noqa: E402
import policy  # noqa: E402

from emhass.outage_log import OutageEvent  # noqa: E402
from tests.test_addon_pipeline_run import (  # noqa: E402, F401
    _reset_zones,
    _write_outages,
    _zone_writes,
    fake_site,
)

NOW = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)


def _event(hours_ago, hours=None, source="measured"):
    start = NOW - timedelta(hours=hours_ago)
    return OutageEvent(start, None if hours is None else start + timedelta(hours=hours), source)


def test_a_long_stretch_without_the_grid_is_off_grid_not_an_outage():
    short, long_done, long_open = _event(50, 4), _event(120, 72), _event(30)
    announced = _event(-5, 48, "scheduled")
    outages, off_grid = policy.split_autonomous([short, long_done, long_open, announced], NOW, 24)
    assert outages == [short, announced]
    assert off_grid == [long_done, long_open]
    assert policy.split_autonomous([_event(10)], NOW, 24) == ([_event(10)], [])  # open, 10 h: an outage
    assert policy.autonomy_hours({}) == 24 and policy.autonomy_hours({"autonomy_after_hours": 1}) == 6


def _open_stretch(monkeypatch, hours):
    start = datetime.now(UTC) - timedelta(hours=hours)
    monkeypatch.setattr(
        pipeline, "load_outage_events", lambda: [OutageEvent(start, None, "measured")]
    )


def test_nothing_is_written_while_the_grid_is_down(fake_site, monkeypatch):  # noqa: F811
    fake_site["setup"](apply_mode=True)
    _reset_zones(fake_site, "95")  # far from any plan: a write if the grid were up
    _open_stretch(monkeypatch, 2)
    report = pipeline.run()
    assert _zone_writes(fake_site) == []
    assert report["advisory"]["writes_paused"] == "grid_down"
    assert report["summary"].splitlines()[0].endswith("сети нет, в инвертор не пишу")
    assert any(line.startswith("• Сети нет: в инвертор не пишу") for line in report["summary"].splitlines())


def test_a_breaker_off_for_days_is_reported_as_off_grid(fake_site, monkeypatch):  # noqa: F811
    fake_site["setup"](apply_mode=True)
    _open_stretch(monkeypatch, 50)
    report = pipeline.run()
    assert _zone_writes(fake_site) == []
    assert report["advisory"]["outage_now"] is None  # no "outage in progress" alerts
    assert report["advisory"]["off_grid_since_utc"]
    assert "Без сети уже 49 ч" in report["summary"] or "Без сети уже 50 ч" in report["summary"]
    assert not report["reserve"]["regime"]["active"]


def test_a_finished_off_grid_stretch_holds_no_reserve(fake_site):  # noqa: F811
    _write_outages(fake_site["data"], [1], hours=72.0)  # three days off-grid, back yesterday
    report = pipeline.run()
    assert not report["reserve"]["regime"]["active"]
    assert report["reserve"]["reserve_kwh"] == 0.0
    fake_site["setup"](autonomy_after_hours=96)  # this site's real outages run longer
    report = pipeline.run()
    assert report["reserve"]["regime"]["active"] and report["reserve"]["reserve_kwh"] > 0


def test_a_grid_change_seen_by_the_poll_waits_in_the_same_queue(monkeypatch):
    queued = []
    monkeypatch.setattr(main, "on_grid_change", lambda old, new: queued.append((old, new)))
    monkeypatch.setattr(pipeline, "resolve_entities", lambda opts: {"grid_binary": "binary_sensor.grid"})
    monkeypatch.setattr(pipeline, "ha_get", lambda path: {"state": "off"})
    monkeypatch.setattr(main, "latest_report", lambda: None)
    main.STATE.update(
        last_trigger=None, grid_state="on", last_run=datetime.now(UTC).isoformat()
    )
    assert main._trigger_reason({}) is None  # not a run now
    assert queued == [("on", "off")]


def test_grid_replans_are_at_most_hourly():
    assert main.GRID_EVENT_MIN_GAP == timedelta(hours=1)
    assert main.OUTAGE_REPLAN == timedelta(hours=1)
