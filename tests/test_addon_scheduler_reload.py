"""The scheduler picks up a saved run time and replan interval without waiting a day."""

import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path[:0] = [str(ADDON / "app"), str(ADDON / "src")]
import main  # noqa: E402


class Stop(Exception):
    pass


def test_saved_run_time_and_replan_apply_at_the_next_tick(monkeypatch):
    tz = ZoneInfo("Europe/Berlin")
    now = datetime.now(tz)
    old_time = (now + timedelta(hours=6)).strftime("%H:%M")
    new_time = (now + timedelta(hours=3)).strftime("%H:%M")
    current = {"time_zone": "Europe/Berlin", "run_time": old_time, "replan_minutes": 120}
    seen_replan, next_runs, threads = [], [], []
    sleeps = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 2:  # first tick: the owner saved new settings
            current.update(run_time=new_time, replan_minutes=15)
        if len(sleeps) > 4:
            raise Stop

    monkeypatch.setattr(main.time, "sleep", fake_sleep)
    monkeypatch.setattr(main.pipeline, "options", lambda: dict(current))
    monkeypatch.setattr(main.data_store, "exists", lambda path: True)
    monkeypatch.setattr(main, "publish_current_hour", lambda: None)
    monkeypatch.setattr(
        main, "_trigger_reason", lambda opts: seen_replan.append(opts["replan_minutes"])
    )

    class FakeThread:
        def __init__(self, target=None, kwargs=None, daemon=None):
            threads.append(target)

        def start(self):
            pass

    monkeypatch.setattr(main.threading, "Thread", FakeThread)
    monkeypatch.setitem(main.STATE, "running", False)
    original = dict.__setitem__

    def track(key, value):
        if key == "next_run":
            next_runs.append(value)

    monkeypatch.setattr(main, "STATE", type("S", (dict,), {
        "__setitem__": lambda self, k, v: (track(k, v), original(self, k, v))[1],
    })(main.STATE))
    with pytest.raises(Stop):
        main.scheduler()
    assert [datetime.fromisoformat(v).strftime("%H:%M") for v in next_runs] == [old_time, new_time]
    assert seen_replan and seen_replan[-1] == 15
    assert threads == []  # rescheduling is not a daily run
