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

    async def no_stats(*args, **kwargs):
        return {}

    monkeypatch.setattr(pipeline, "_ws_request", no_stats)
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


def test_small_reversals_survive_five_minute_chart_and_unsigned_statistics(site, monkeypatch):
    import energy_history

    async def statistics(command, **kwargs):
        if command["period"] != "5minute":
            return {}
        return {
            site[entity]: [
                {
                    "start": (START + timedelta(minutes=5 * i)).isoformat(),
                    "mean": watts,
                    "min": watts,
                }
                for i in range(12)
            ]
            for entity, watts in (("entity_load_power", 600), ("entity_pv_power", 1200))
        }

    def history(a, b, ids):
        if a < START:
            return {}
        return {
            site["entity_grid_power"]: states((0, 60), (2, -60), (5, 0)),
            site["entity_battery_power"]: states((0, -120), (2, 120), (5, 0)),
        }

    monkeypatch.setattr(pipeline, "_ws_request", statistics)
    monkeypatch.setattr(pipeline, "fetch_history", history)
    report = energy_history.report(site, "day", "", "", START + timedelta(hours=1))
    assert report["totals"]["home"] == pytest.approx(0.6)
    assert report["totals"]["solar"] == pytest.approx(1.2)
    assert len(report["rows"]) == 1
    detail = report["chart_rows"]
    assert len(detail) == 12
    assert detail[0]["import"] == pytest.approx(0.002)
    assert detail[0]["export"] == pytest.approx(0.003)
    assert detail[0]["charge"] == pytest.approx(0.004)
    assert detail[0]["discharge"] == pytest.approx(0.006)
    assert detail[0]["home"] == pytest.approx(0.05)
    assert sum(r["export"] for r in detail) == report["totals"]["export"]


def test_cache_reuses_good_hours_either_side_of_gap_and_skips_live_tail(site, monkeypatch):
    import energy_history

    now = START + timedelta(hours=3, minutes=31)
    calls = []

    def history(a, b, ids):
        if a < START:
            return {}
        calls.append((a, b))
        h = {e: states((0, 200)) for e in ids}
        h[site["entity_grid_power"]] = states((0, 60), (65, "unknown"), (70, -60))
        return h

    monkeypatch.setattr(pipeline, "fetch_history", history)
    one = energy_history.report(site, "day", "", "", now)
    calls.clear()
    two = energy_history.report(site, "day", "", "", now + timedelta(minutes=1))
    assert two["rows"][:3] == one["rows"][:3]
    assert two["rows"][1]["grid_s"] == 3300
    assert two["rows"][-1]["seconds"] == 1920
    assert sorted(calls) == [
        (START + timedelta(hours=1), START + timedelta(hours=2)),
        (START + timedelta(hours=3), now + timedelta(minutes=1)),
    ]


def test_sub_microsecond_drift_keeps_hour_eligible_for_cache_and_peak(site, monkeypatch):
    import energy_history
    import power_flow

    original = power_flow.intervals

    def drift(*args):
        for row in original(*args):
            row["home_s"] -= 1e-11
            yield row

    monkeypatch.setattr(power_flow, "intervals", drift)
    monkeypatch.setattr(
        pipeline,
        "fetch_history",
        lambda a, b, ids: {e: [{"last_changed": a.isoformat(), "state": "500"}] for e in ids},
    )
    now = START + timedelta(hours=1, minutes=30)
    first = energy_history.report(site, "day", "", "", now)
    assert first["peak"]["kw"] == pytest.approx(0.5)
    monkeypatch.setattr(pipeline, "fetch_history", lambda *_: {})
    second = energy_history.report(site, "day", "", "", now)
    assert second["totals"]["home"] == pytest.approx(0.5)
    assert second["rows"][1]["home"] is None


def test_hourly_mean_after_purge_never_creates_grid_or_battery_flows(site, monkeypatch):
    import energy_history

    async def statistics(command, **kwargs):
        if command["period"] != "hour":
            return {}
        return {
            site[entity]: [{"start": int(START.timestamp() * 1000), "mean": 1400}]
            for entity in ("entity_load_power", "entity_grid_power", "entity_battery_power")
        }

    monkeypatch.setattr(pipeline, "_ws_request", statistics)
    report = energy_history.report(site, "day", "2026-06-17", "", START + timedelta(days=40))
    assert report["totals"]["home"] == pytest.approx(1.4)
    assert report["totals"]["estimated"] == ["home"]
    assert report["totals"]["import"] is report["totals"]["discharge"] is None
    assert not report.get("chart_rows")


def test_saved_detail_for_an_audited_hour_survives_recorder_purge(site, monkeypatch):
    import energy_history

    monkeypatch.setattr(
        pipeline,
        "fetch_history",
        lambda a, b, ids: {e: [{"last_changed": a.isoformat(), "state": "500"}] for e in ids},
    )
    now = START + timedelta(days=2)
    audit = pipeline._rows_for_hours(site, pipeline.resolve_entities(site), [START])
    pipeline.data_store.append_jsonl(pipeline.DATA / "hourly_audit.jsonl", audit)
    result = energy_history.report(site, "day", "2026-06-17", "", now)
    assert len(result["chart_rows"]) == 288
    monkeypatch.setattr(pipeline, "fetch_history", lambda *_: {})
    saved = energy_history.report(site, "day", "2026-06-17", "", now)
    assert saved["chart_rows"] == result["chart_rows"]
    assert saved["totals"]["import"] == pytest.approx(12)


def test_statistics_failure_uses_raw_history_including_unavailable_state(site, monkeypatch):
    import energy_history

    async def unavailable(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(pipeline, "_ws_request", unavailable)
    monkeypatch.setattr(
        pipeline,
        "fetch_history",
        lambda *_: {
            site["entity_load_power"]: states((0, 1000), (30, "unavailable"), (45, 2000)),
        },
    )
    result = energy_history.report(site, "day", "", "", START + timedelta(hours=1))
    assert result["totals"]["home"] == pytest.approx(1)
    assert result["totals"]["home_s"] == 2700
    assert result["chart_rows"][6]["home"] is None
    assert not result["recorder_error"]


def test_partial_statistics_do_not_replace_raw_data_for_multiple_inverters(site, monkeypatch):
    import energy_history

    site["extra_inverters"] = [{"entity_load_power": "sensor.second_load"}]

    async def stats(command, **kwargs):
        return {
            site["entity_load_power"]: [
                {"start": (START + timedelta(minutes=5 * i)).isoformat(), "mean": 1000, "min": 1000}
                for i in range(12)
            ]
        }

    monkeypatch.setattr(pipeline, "_ws_request", stats)
    monkeypatch.setattr(
        pipeline, "fetch_history", lambda a, b, ids: {e: states((0, 1000)) for e in ids}
    )
    result = energy_history.report(site, "day", "", "", START + timedelta(hours=1))
    assert result["totals"]["home"] == pytest.approx(2)


def test_no_five_minute_chart_when_all_readings_are_missing(site):
    import energy_history

    report = energy_history.report(site, "day", "", "", START + timedelta(hours=3))
    assert report["totals"]["import"] is None
    assert not report["chart_rows"]


@pytest.fixture
def deye(site, monkeypatch):
    # Renamed entities, plus an unrelated inverter with the same profile.
    fields = (
        "energy_import",
        "energy_export",
        "battery_charge",
        "battery_discharge",
        "load_consumption",
        "production",
    )
    reg = []
    for device in ("other", "ours"):
        for item in ["grid_power", "battery_power", "load_power", "pv_power"] + [
            prefix + key for prefix in ("total_", "today_") for key in fields
        ]:
            sensor = site.get("entity_" + item) if device == "ours" else None
            reg.append(
                {
                    "entity_id": sensor or f"sensor.{device}_{item}",
                    "platform": "solarman",
                    "config_entry_id": device,
                    "device_id": device,
                    "unique_id": f"{device}_{item}_sensor",
                }
            )

    def change(i, amount):
        return {
            "start": int((START + timedelta(hours=i)).timestamp() * 1000),
            "change": amount,
            "state": 20 + amount,
        }

    stats = {
        f"sensor.ours_total_{name}": [change(i, value) for i in range(-72, 48)]
        for name, value in zip(fields, (2, 0, 0.1, 0.3, 1.5, 0.5), strict=True)
    }
    live = {}

    async def ws(command, **kwargs):
        if command["type"] == "config/entity_registry/list":
            return reg
        if command["period"] == "hour":
            return {e: stats[e] for e in command["statistic_ids"] if e in stats}
        return {}

    def state(path, **kwargs):
        name = path.split("/")[-1]
        if name not in live:
            raise OSError
        return {
            "state": live[name],
            "attributes": {"unit_of_measurement": "kWh", "device_class": "energy"},
            "last_updated": (START + timedelta(minutes=10)).isoformat(),
        }

    monkeypatch.setattr(pipeline, "_ws_request", ws)
    monkeypatch.setattr(pipeline, "ha_get", state)
    return stats, live, reg


def test_deye_closed_days_use_history_with_zero_export_and_no_raw_reads(site, deye, monkeypatch):
    import energy_history

    monkeypatch.setattr(pipeline, "fetch_history", lambda *_: pytest.fail("complete counters"))
    monkeypatch.setattr(energy_history, "_archive", lambda *_: pytest.fail("power archive opened"))
    result = energy_history.report(
        site, "custom", "2026-06-17", "2026-06-18", START + timedelta(days=40)
    )
    assert result["totals"]["import"] == 96
    assert result["totals"]["export"] == 0
    assert result["totals"]["charge"] == pytest.approx(4.8)
    assert result["totals"]["discharge"] == pytest.approx(14.4)
    assert result["totals"]["home"] == 72
    assert result["totals"]["solar"] == 24
    assert result["previous"]["import"] == 96
    assert result["rows"][0]["grid_s"] == 86400
    assert result["totals"]["meter_s"]["import"] == 48 * 3600
    assert result["routes"]["battery"]["home"] > 0


def test_balance_matches_charge_in_time_and_preserves_meter_totals():
    import energy_history

    def hour(grid, solar, home, charge, discharge, export):
        return dict(
            seconds=3600, grid_s=3600, solar_s=3600, battery_s=3600, home_s=3600,
            **{"import": grid}, solar=solar, home=home, charge=charge, discharge=discharge,
            export=export,
        )

    hours = [hour(4, 0, 1, 3, 0, 0), hour(0, 5, 2, 2, 0, 1), hour(0, 0, 3, 0, 3, 0)]
    totals = energy_history._sum(hours)
    routes = energy_history._balance_routes(hours, totals)
    assert routes["import"]["battery"] == 3
    assert routes["solar"]["battery"] == 2
    assert routes["solar"]["export"] == 1
    assert routes["battery"]["home"] == 3
    # A live daily meter can disagree with the sum of its hourly deltas.
    for home in (5.8, 6.2):
        adjusted = dict(totals, home=home, charge=5.1, export=0.99)
        routes = energy_history._balance_routes(hours, adjusted)
        for source, key in (("solar", "solar"), ("import", "import"), ("battery", "discharge")):
            assert sum(routes[source].values()) == pytest.approx(adjusted[key])
        for sink, key in (("home", "home"), ("export", "export"), ("battery", "charge")):
            assert sum(r.get(sink, 0) for r in routes.values()) == pytest.approx(adjusted[key])
        assert all(v >= 0 for r in routes.values() for v in r.values())
    hours[0]["grid_s"] = 0
    assert energy_history._balance_routes(hours, totals) is None


def test_deye_gap_falls_back_only_for_missing_direction_and_hour(site, deye, monkeypatch):
    import energy_history

    stats, _, _ = deye
    stats["sensor.ours_total_energy_export"][72]["change"] = -2
    stats["sensor.ours_total_load_consumption"][73]["change"] = None
    monkeypatch.setattr(
        pipeline,
        "fetch_history",
        lambda *_: {
            site["entity_grid_power"]: states((0, 4000), (30, -3000), (60, -2000)),
            site["entity_load_power"]: states((0, 500)),
        },
    )
    result = energy_history.report(
        site, "custom", "2026-06-17", "2026-06-18", START + timedelta(days=4)
    )
    assert result["totals"]["import"] == 96
    assert result["totals"]["export"] == 1.5
    assert result["totals"]["home"] == 71
    assert result["totals"]["meter_s"]["export"] == 47 * 3600
    assert result["totals"]["grid_s"] == 48 * 3600


def test_deye_current_day_and_overview_use_today_meter_even_when_zero(site, deye, monkeypatch):
    import energy_history
    import power_flow

    _, live, _ = deye
    live.update({"sensor.ours_today_energy_import": "1.7", "sensor.ours_today_energy_export": "0"})
    monkeypatch.setattr(
        pipeline,
        "fetch_history",
        lambda *_: {
            site["entity_grid_power"]: states((0, -400)),
            site["entity_load_power"]: states((0, 1000)),
        },
    )
    now = START + timedelta(minutes=30)
    result = energy_history.report(site, "day", "", "", now)
    overview = power_flow.today(site, now)
    for item in (result["totals"], overview):
        assert item["import"] == 1.7
        assert item["export"] == 0
        assert item["home"] == 0.5
    assert result["chart_rows"][0]["export"] > 0
    assert result["totals"]["meter_s"]["export"] == 1800


def test_deye_running_range_uses_meter_delta_only_for_unfinished_hour(site, deye):
    import energy_history

    _, live, _ = deye
    live.update(
        {"sensor.ours_total_energy_import": "22.4", "sensor.ours_today_energy_import": "1.8"}
    )
    report = energy_history.report(
        site, "custom", "2026-06-16", "2026-06-17", START + timedelta(minutes=30)
    )
    assert report["totals"]["import"] == pytest.approx(48.4)
    assert report["previous"]["import"] == 48
    assert report["totals"]["coverage"]["import"] == 24.5 * 3600
    assert report["totals"]["coverage"]["export"] == 24 * 3600


def test_deye_never_mix_devices_or_use_a_single_meter_for_a_multi_inverter_port(site, deye):
    import energy_history

    _, _, reg = deye
    site["extra_inverters"] = [{"entity_grid_power": "sensor.other_grid_power"}]
    reg[:] = [r for r in reg if r["entity_id"] != "sensor.ours_total_production"]
    result = energy_history.report(
        site, "custom", "2026-06-17", "2026-06-18", START + timedelta(days=3)
    )
    assert result["totals"]["solar"] is None
    assert result["totals"]["import"] is None
    assert result["totals"]["home"] == 72


def test_invalid_counter_hour_cannot_hide_other_readings(site, deye):
    import energy_history

    stats, _, _ = deye
    stats["sensor.ours_total_energy_import"].append({"start": "bad", "change": 3000})
    stats["sensor.ours_total_energy_import"].append(
        {
            "start": START.isoformat(),
            "end": (START + timedelta(minutes=5)).isoformat(),
            "change": 2000,
        }
    )
    result = energy_history.report(
        site, "custom", "2026-06-17", "2026-06-18", START + timedelta(days=7)
    )
    assert result["totals"]["import"] == 96
    assert result["totals"]["home"] == 72


def test_overview_missing_one_direction_never_marks_the_other_counter_incomplete(
    site, deye, monkeypatch
):
    import power_flow

    _, live, _ = deye
    live["sensor.ours_today_energy_import"] = "3.1"
    monkeypatch.setattr(power_flow, "_prefix", None)
    monkeypatch.setattr(
        pipeline,
        "fetch_history",
        lambda *_: {
            site["entity_grid_power"]: states((0, -500), (30, "unavailable")),
        },
    )
    row = power_flow.today(site, START + timedelta(hours=1))
    assert row["import"] == 3.1
    assert row["export"] == 0.25
    assert row["partial_fields"] == ["export"]


def test_stale_positive_day_counter_is_not_yesterdays_energy(site, deye, monkeypatch):
    import power_flow

    _, live, _ = deye
    live["sensor.ours_today_energy_import"] = "12"
    monkeypatch.setattr(power_flow, "_prefix", None)
    monkeypatch.setattr(
        pipeline,
        "fetch_history",
        lambda *_: {
            site["entity_grid_power"]: states((1440, 600)),
        },
    )
    assert power_flow.today(site, START + timedelta(days=1, minutes=1))["import"] == 0.01


def test_week_has_no_duplicate_when_partial_hour_rolls_over(site, deye):
    import energy_history

    _, live, _ = deye
    live["sensor.ours_total_energy_import"] = "22.4"
    result = energy_history.report(site, "week", "", "", START + timedelta(hours=1))
    assert result["totals"]["import"] == 98
    assert result["rows"][-1]["import"] == 2


def test_history_uses_daily_changes_only_for_missing_hours(site, deye, monkeypatch):
    import energy_history

    stats, _, _ = deye
    exported = stats["sensor.ours_total_energy_export"]
    # A reset-aware change at midnight, a genuine zero, and a conflicting
    # daily reading which must not replace a valid zero from the lifetime meter.
    stats["sensor.ours_today_energy_export"] = [
        dict(exported[72], state=0.2, change=0.2),
        dict(exported[73], state=0.2, change=0),
        dict(exported[74], state=0.7, change=0.5),
    ]
    del exported[72:74]
    stats["sensor.ours_today_production"] = stats.pop("sensor.ours_total_production")
    monkeypatch.setattr(energy_history, "_archive", lambda *_: pytest.fail("all metered"))
    result = energy_history.report(
        site, "custom", "2026-06-17", "2026-06-18", START + timedelta(days=40)
    )
    assert result["totals"]["export"] == pytest.approx(0.2)
    assert result["totals"]["solar"] == 24
    assert result["totals"]["meter_s"]["export"] == 48 * 3600
    assert result["routes"] and result["route_totals"] is None


def test_meter_recovery_does_not_count_filled_energy_twice():
    import energy_history

    second, third = START + timedelta(hours=1), START + timedelta(hours=2)
    daily = {second: (1.2, 1.2)}
    totals = {START: (0.1, 10), third: (2, 12)}
    assert dict(energy_history._meter_changes(totals, daily, None))[third] == 0.8
    totals[third] = (0.3, 0.3)  # meter reset
    assert dict(energy_history._meter_changes(totals, daily, None))[third] == 0.3


def test_routes_only_use_overlapping_intervals_without_truncating_cards(site, deye):
    import energy_history

    stats, _, _ = deye
    exported = stats["sensor.ours_total_energy_export"]
    stats["sensor.ours_today_energy_export"] = [dict(exported[72], change=-1)]
    del exported[72]
    del stats["sensor.ours_total_production"][73]
    result = energy_history.report(
        site, "custom", "2026-06-17", "2026-06-18", START + timedelta(days=40)
    )
    assert result["totals"]["home"] == 72
    assert result["totals"]["coverage"]["export"] == 47 * 3600
    assert result["totals"]["coverage"]["solar"] == 47 * 3600
    common = result["route_totals"]
    assert common["seconds"] == 46 * 3600
    assert common["home"] == 69
    assert common["solar"] == 23
    assert sum(part.get("home", 0) for part in result["routes"].values()) == pytest.approx(69)
    exported.clear()
    empty = energy_history.report(
        site, "custom", "2026-06-17", "2026-06-18", START + timedelta(days=40)
    )
    assert empty["totals"]["export"] is None
    assert empty["routes"] is empty["route_totals"] is None
