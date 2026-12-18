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


def _open_stretch(monkeypatch, hours, site=None):
    if site is not None:
        site["states"]["binary_sensor.inverter_grid"] = "off"
    start = datetime.now(UTC) - timedelta(hours=hours)
    monkeypatch.setattr(
        pipeline, "load_outage_events", lambda: [OutageEvent(start, None, "measured")]
    )


def test_nothing_is_written_while_the_grid_is_down(fake_site, monkeypatch):  # noqa: F811
    fake_site["setup"](apply_mode=True)
    _reset_zones(fake_site, "95")  # far from any plan: a write if the grid were up
    _open_stretch(monkeypatch, 2, fake_site)
    report = pipeline.run()
    assert _zone_writes(fake_site) == []
    assert report["advisory"]["writes_paused"] == "grid_down"
    assert report["summary"].splitlines()[0].endswith("сети нет, в инвертор не пишу")
    assert any(line.startswith("• Сети нет: в инвертор не пишу") for line in report["summary"].splitlines())


def test_a_breaker_off_for_days_is_reported_as_off_grid(fake_site, monkeypatch):  # noqa: F811
    fake_site["setup"](apply_mode=True)
    _open_stretch(monkeypatch, 50, fake_site)
    report = pipeline.run()
    assert _zone_writes(fake_site) == []
    assert report["advisory"]["outage_now"] is None  # no "outage in progress" alerts
    assert report["advisory"]["off_grid_since_utc"]
    assert "Без сети уже 49 ч" in report["summary"] or "Без сети уже 50 ч" in report["summary"]
    assert not report["reserve"]["regime"]["active"]


def test_a_stale_open_outage_does_not_pause_the_writes(fake_site, monkeypatch):  # noqa: F811
    # The journal still has the stretch open (the recorder went quiet), but
    # the grid sensor says the grid is up: the plan is written as usual.
    fake_site["setup"](apply_mode=True)
    _reset_zones(fake_site, "95")
    _open_stretch(monkeypatch, 50)
    report = pipeline.run()
    assert _zone_writes(fake_site)
    assert report["advisory"]["writes_paused"] is None
    assert report["advisory"]["off_grid_since_utc"] is None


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
        last_trigger=None, grid_state="on", last_run=datetime.now(UTC).isoformat(),
        last_scheduled_run=datetime.now(UTC).isoformat(),
    )
    assert main._trigger_reason({}) is None  # not a run now
    assert queued == [("on", "off")]


def test_grid_replans_are_at_most_hourly():
    assert main.GRID_EVENT_MIN_GAP == timedelta(hours=1)
    assert main.OUTAGE_REPLAN == timedelta(hours=1)


def _soc_off_plan(monkeypatch):
    monkeypatch.setattr(pipeline, "resolve_entities", lambda opts: {"grid_binary": "", "soc": "sensor.soc"})
    monkeypatch.setattr(pipeline, "ha_get", lambda path: {"state": "30"})
    monkeypatch.setattr(main, "latest_report", lambda: {"advisory": {"optimizer": {"soc_opt": [0.9] * 48}}})
    monkeypatch.setattr(main, "soc_deviation_reason", lambda report, actual, now: "SOC вне плана")


def test_event_runs_do_not_push_the_replan_away(monkeypatch):
    # A SOC event run 25 minutes ago; the last full replan three hours ago.
    _soc_off_plan(monkeypatch)
    now = datetime.now(UTC)
    main.STATE.update(
        last_trigger={"reason": "SOC вне плана", "at": (now - timedelta(minutes=25)).isoformat()},
        last_run=(now - timedelta(minutes=25)).isoformat(),
        last_scheduled_run=(now - timedelta(hours=3)).isoformat(),
    )
    assert main._trigger_reason({"replan_minutes": 120}) == main.REASON_REPLAN
    main.STATE["last_scheduled_run"] = (now - timedelta(minutes=30)).isoformat()
    assert main._trigger_reason({"replan_minutes": 120}) == "SOC вне плана"


def test_only_a_full_run_restarts_the_replan_interval(monkeypatch):
    monkeypatch.setattr(main.pipeline, "sync_options", lambda: None)
    monkeypatch.setattr(main, "configuration_ready", lambda: True)
    monkeypatch.setattr(main.data_store, "exists", lambda path: False)
    monkeypatch.setattr(main.pipeline, "bootstrap", lambda opts: None)
    monkeypatch.setattr(main.retrain, "retrain_if_due", lambda force=False: {})
    monkeypatch.setattr(main.pipeline, "run", lambda **kwargs: {})
    monkeypatch.setattr(main.pipeline, "notify_problem", lambda *args: None)
    main.STATE.update(running=False, last_scheduled_run=None)
    main.run_pipeline(scheduled=False)
    assert main.STATE["last_scheduled_run"] is None and main.STATE["last_run"]
    main.run_pipeline(scheduled=True)
    assert main.STATE["last_scheduled_run"] == main.STATE["last_run"]


def test_the_grid_return_replans_at_once_and_writes_the_plan(monkeypatch):
    runs = []
    monkeypatch.setattr(main, "run_pipeline", lambda **kwargs: runs.append(kwargs))
    now = datetime.now(UTC)
    main.STATE.update(
        running=False, grid_event_pending=True, grid_state="on",
        last_grid_run=(now - timedelta(minutes=10)).isoformat(), last_grid_run_state="off",
    )
    main._run_for_grid_event()  # 10 minutes after the outage run: no wait
    assert runs == [{"notify": "always", "scheduled": True}]
    # The grid drops again within the hour: that run waits for the gap.
    timers = []
    monkeypatch.setattr(main.threading, "Timer", lambda delay, fn: timers.append(delay) or _Idle())
    main.STATE.update(grid_state="off", grid_event_pending=True)
    main._run_for_grid_event()
    assert len(runs) == 1 and timers and timers[0] > 3000


class _Idle:
    def start(self):
        pass


def test_the_panel_shows_the_next_replan():
    now = datetime.now(UTC)
    main.STATE.update(
        next_run=(now + timedelta(hours=20)).isoformat(),
        last_scheduled_run=(now - timedelta(minutes=30)).isoformat(),
    )
    nxt = datetime.fromisoformat(main.next_run_utc({"replan_minutes": 120}))
    assert abs((nxt - (now + timedelta(minutes=90))).total_seconds()) < 5
