"""Calendar energy uses the same signed power as the live flow card."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path[:0] = [str(ADDON / "app"), str(ADDON / "src")]

import main  # noqa: E402
import pipeline  # noqa: E402

from tests.test_addon_pipeline_run import default_options  # noqa: E402

START = datetime(2026, 6, 17, tzinfo=UTC)


@pytest.fixture
def site(monkeypatch, tmp_path):
    opts = dict(default_options(), time_zone="UTC")
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    monkeypatch.setattr(pipeline, "options", lambda: opts)
    monkeypatch.setattr(pipeline, "fetch_history", lambda *_: {})
    return opts


def states(*changes):
    return [
        {"last_changed": (START + timedelta(minutes=m)).isoformat(), "state": str(v)}
        for m, v in changes
    ]


def request(query):
    responses = []
    handler = SimpleNamespace(
        path="/api/energy?" + query,
        _json=lambda status, data: responses.append((status, data)),
    )
    main.Handler.do_GET(handler)
    return responses[0]


def test_archived_hour_retains_both_directions_after_recorder_purge(site, monkeypatch):
    history = {
        site["entity_grid_power"]: states((0, 4000), (30, -3000), (60, 0)),
        site["entity_load_power"]: states((0, 1000), (60, 3000)),
        site["entity_battery_power"]: states((0, -2000), (15, 1000)),
    }
    monkeypatch.setattr(pipeline, "fetch_history", lambda *_: history)
    rows = pipeline._rows_for_hours(
        site, pipeline.resolve_entities(site), [START, START + timedelta(hours=1)]
    )
    assert rows[0]["grid_power_kw_raw_sign"] == 0.5
    assert rows[0]["flow_import"] == 2
    assert rows[0]["flow_export"] == 1.5
    pipeline.data_store.append_jsonl(pipeline.DATA / "hourly_audit.jsonl", rows)
    monkeypatch.setattr(pipeline, "fetch_history", lambda *_: {})
    status, data = request("period=day&date=2026-06-17")
    assert status == 200
    assert data["totals"]["import"] == 2
    assert data["totals"]["export"] == 1.5
    assert data["totals"]["charge"] == 0.5
    assert data["totals"]["discharge"] == 1.75
    assert data["rows"][1]["export"] == 0
    assert data["rows"][2]["export"] is None
    assert data["average"] == 2
    assert data["peak"]["kw"] == 3
    assert data["totals"]["grid_s"] == 7200


def test_legacy_net_cannot_recover_gross_flow_and_unknown_is_not_zero(site, monkeypatch):
    pipeline.data_store.append_jsonl(
        pipeline.DATA / "hourly_audit.jsonl",
        [
            {
                "start_utc": START.isoformat(),
                "grid_power_kw_raw_sign": 0.5,
                "load_kw": 1,
                "export_kwh": 0,
            },
        ],
    )
    _, data = request("period=day&date=2026-06-17")
    assert data["totals"]["import"] is None and data["totals"]["export"] is None
    assert data["totals"]["home"] == 1
    assert data["totals"]["estimated"]
    monkeypatch.setattr(
        pipeline,
        "fetch_history",
        lambda *_: {
            site["entity_grid_power"]: states(
                (0, 4000), (15, "unavailable"), (30, -3000), (60, "unknown")
            ),
        },
    )
    _, data = request("period=custom&date=2026-06-17&end=2026-06-18")
    assert len(data["rows"]) == 2
    assert data["totals"]["grid_s"] == 2700
    assert data["totals"]["import"] == 1
    assert data["totals"]["export"] == 1.5
    assert data["rows"][1]["import"] is None


@pytest.mark.parametrize(("day", "count"), [("2026-10-25", 25), ("2026-03-29", 23)])
def test_site_calendar_hours_and_repeated_timestamps(site, monkeypatch, day, count):
    site["time_zone"] = "Europe/Berlin"
    monkeypatch.setattr(
        pipeline,
        "fetch_history",
        lambda start, *_: {
            site["entity_grid_power"]: [{"last_changed": start.isoformat(), "state": "1000"}],
        },
    )
    _, data = request("period=day&date=" + day)
    assert len(data["rows"]) == count
    assert len({row["start"] for row in data["rows"]}) == count
    assert data["totals"]["import"] == count
    assert data["totals"]["export"] == 0


def test_running_calendar_period_compares_same_elapsed_hours(site, monkeypatch):
    import energy_history

    monkeypatch.setattr(
        pipeline,
        "fetch_history",
        lambda start, *_: {
            site["entity_grid_power"]: [{"last_changed": start.isoformat(), "state": "-500"}],
        },
    )
    now = START + timedelta(minutes=30)
    week = energy_history.report(site, "week", "", "", now)
    assert week["first"] == "2026-06-15" and week["last"] == "2026-06-17"
    assert week["totals"]["export"] == 24.25
    assert week["previous"]["export"] == 24.25
    month = energy_history.report(site, "month", "2026-02-25", "", now)
    assert len(month["rows"]) == 28
    assert month["previous"]["export"] == 372


@pytest.mark.parametrize(
    "query",
    [
        "period=no",
        "period=day&date=abc",
        "period=custom&date=2026-06-18&end=2026-06-17",
        "period=custom&date=2026-06-17",
        "period=day&date=9999-12-31",
    ],
)
def test_invalid_period(site, query):
    assert request(query)[0] == 400


def test_restored_day_survives_purge_without_reusing_another_meters_readings(site, monkeypatch):
    import energy_history

    def history(start, end, entities):
        return {e: [{"last_changed": start.isoformat(), "state": 500}] for e in entities}

    monkeypatch.setattr(pipeline, "fetch_history", history)
    now = START + 3 * timedelta(days=1)
    result = energy_history.report(site, "day", "2026-06-17", "", now)
    assert result["totals"]["import"] == 12
    monkeypatch.setattr(pipeline, "fetch_history", lambda *_: {})
    restored = energy_history.report(site, "day", "2026-06-17", "", now)
    assert restored["totals"]["import"] == 12
    site["entity_grid_power"] = "sensor.another_meter"
    changed = energy_history.report(site, "day", "2026-06-17", "", now)
    assert changed["totals"]["import"] is None


def test_missing_archived_port_is_null_even_when_frame_drops_empty_keys(site):
    pipeline.data_store.append_jsonl(
        pipeline.DATA / "hourly_audit.jsonl",
        [
            {"start_utc": START.isoformat(), "flow_grid_s": 0, "flow_home_s": 3600, "flow_home": 2},
        ],
    )
    _, result = request("period=day&date=2026-06-17")
    assert result["rows"][0]["import"] is None
    assert result["rows"][0]["export"] is None
    assert result["rows"][0]["home"] == 2


def test_current_month_never_compares_more_days_than_previous_month_has(site):
    import energy_history

    report = energy_history.report(site, "month", "", "", datetime(2026, 3, 31, 10, tzinfo=UTC))
    assert report["previous"]["seconds"] == 28 * 86400
    assert report["comparable"] is False


def test_calendar_does_not_accept_a_future_anchor_in_this_week(site):
    import energy_history

    with pytest.raises(ValueError):
        energy_history.report(site, "week", "2026-06-19", "", START)
