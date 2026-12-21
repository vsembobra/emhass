"""Directional energy on the live power card."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import power_flow as flow  # noqa: E402


def test_reversals_are_split_after_summing_inverters():
    start = datetime(2026, 12, 20, tzinfo=UTC)
    end = start + timedelta(hours=1)
    ports = {"battery": [("a", 0.001), ("b", 0.001)], "grid": [("g", 0.001)]}
    samples = {
        "a": [(start, -2000), (start + timedelta(minutes=15), 1000)],
        "b": [(start, 1000)],
        "g": [(start, 600), (start + timedelta(minutes=30), -400)],
    }
    totals = flow.integrate(ports, samples, start, end)
    assert totals["battery"] == pytest.approx((1.5, 0.25, 3600))
    assert totals["grid"] == pytest.approx((0.3, 0.2, 3600))


def test_today_counts_live_hour_and_resets_at_site_midnight(monkeypatch):
    from tests.test_addon_pipeline_run import default_options

    opts = dict(default_options(), time_zone="Europe/Istanbul")
    calls = []

    def history(start, end, ids):
        calls.append(start)
        return {opts["entity_load_power"]: [{"last_changed": start.isoformat(), "state": "1000"}]}

    monkeypatch.setattr(flow.pipeline, "fetch_history", history)
    monkeypatch.setattr(flow, "_prefix", None)
    now = datetime(2026, 12, 20, 20, 30, tzinfo=UTC)
    first = flow.today(opts, now)
    assert first["home"] == 23.5 and first["solar"] is None
    assert flow.today(opts, now + timedelta(minutes=3))["home"] == 23.55
    assert calls[1] > calls[0]
    assert flow.today(opts, now + timedelta(hours=1))["home"] == 0.5
    assert calls[-1] == now + timedelta(minutes=30)


def test_today_preserves_gaps_and_zero_on_other_direction(monkeypatch):
    from tests.test_addon_pipeline_run import default_options

    opts = dict(default_options(), time_zone="UTC")
    now = datetime(2026, 12, 20, 1, tzinfo=UTC)
    states = [
        {"last_changed": (now - timedelta(minutes=m)).isoformat(), "state": value}
        for m, value in [(65, "2000"), (45, "unavailable"), (30, "1000")]
    ]
    monkeypatch.setattr(flow, "_prefix", None)
    monkeypatch.setattr(
        flow.pipeline, "fetch_history", lambda *_: {opts["entity_grid_power"]: states}
    )
    totals = flow.today(opts, now)
    assert totals["partial"] == ["grid"]
    assert totals["import"] == 1
    assert totals["export"] == 0
    assert totals["charge"] is None


def test_overview_totals_endpoint(monkeypatch):
    from types import SimpleNamespace

    import main

    from tests.test_addon_pipeline_run import default_options

    monkeypatch.setattr(flow.pipeline, "options", default_options)
    monkeypatch.setattr(flow, "today", lambda opts: {"home": 0.5})
    responses = []
    handler = SimpleNamespace(
        path="/api/power_today", _json=lambda code, data: responses.append((code, data))
    )
    main.Handler.do_GET(handler)
    assert responses == [(200, {"home": 0.5})]
