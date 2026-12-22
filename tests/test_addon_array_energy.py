"""Daily MPPT accounting uses actual durations and separate hardware meters."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "addon_emhass_shadow"
sys.path[:0] = [str(APP / "app"), str(APP / "src")]
import array_energy as energy  # noqa: E402
import discovery  # noqa: E402
import pipeline  # noqa: E402
import settings_lists  # noqa: E402

START = datetime(2026, 6, 10, tzinfo=UTC)
NOW = START + timedelta(days=1, hours=4)


def site():
    return {
        "time_zone": "UTC",
        "panel_kwp": 4,
        "panel_name": "East",
        "panel_mppt": "sensor.east",
        "extra_pv_arrays": [{"name": "West", "kwp": 2, "mppt": "sensor.west"}],
        "entity_pv_counter": "sensor.production",
    }


def samples(unit, *points):
    return [
        {
            "last_changed": (START + timedelta(seconds=s)).isoformat(),
            "state": str(v),
            "attributes": {"unit_of_measurement": unit},
        }
        for s, v in points
    ]


def history():
    return {
        "sensor.east": samples(
            "W", (0, 0), *((i, 2000) for i in range(3600, 7200, 300)), (7200, 0)
        ),
        "sensor.west": samples("kW", (0, 0), *((i, 1) for i in range(3600, 7200, 300)), (7200, 0)),
        "sensor.production": samples("kWh", (-60, 100), (7100, 103.06)),
    }


def read(monkeypatch, tmp_path, rows, opts=None, now=NOW):
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    monkeypatch.setattr(pipeline, "fetch_history", lambda *args: rows)
    monkeypatch.setattr(pipeline, "fetch_statistics", lambda *args: {})
    return energy.report(opts or site(), "2026-06-10", 1, now)["days"][0]


def test_reconcile(monkeypatch, tmp_path):
    day = read(monkeypatch, tmp_path, history())
    east, west = day["arrays"]
    assert east["raw"] == pytest.approx(2)
    assert east["kwh"] == pytest.approx(2.04)
    assert west["kwh"] == pytest.approx(1.02)
    assert sum(east["hours"]) == pytest.approx(east["kwh"])
    assert day["meters"][0]["status"] == "matched"
    assert day["meters"][0]["delta"] == pytest.approx(0.06)
    # A closed day's measurement survives a restart and Recorder purging its rows.
    assert read(monkeypatch, tmp_path, {}) == day
    assert read(monkeypatch, tmp_path, {}, dict(site(), panel_mppt="sensor.rewired"))["partial"]


def test_subsecond_and_gaps(monkeypatch, tmp_path):
    rows = history()
    rows["sensor.east"] = samples("W", (0, 0), (3599.5, 3600), (3601, "unavailable"), (5500, 0))
    day = read(monkeypatch, tmp_path, rows)
    assert day["arrays"][0]["hours"][:2] == pytest.approx([0.0005, 0.001])
    assert day["partial"]
    assert day["meters"][0]["status"] == "partial"
    assert day["arrays"][1]["kwh"] == pytest.approx(1)


@pytest.mark.parametrize(
    "missing", [[], samples("V", (0, 500)), samples("W", (0, 1000), (7200, 0))]
)
def test_missing_wrong_unit_or_stuck(monkeypatch, tmp_path, missing):
    rows = history()
    rows["sensor.east"] = missing
    day = read(monkeypatch, tmp_path, rows)
    assert day["partial"]
    assert day["meters"][0]["status"] == "partial"


@pytest.mark.parametrize(
    "points,status",
    [
        ([(-5, 20000), (30, 0), (7200, 3060)], "matched"),
        ([(0, 0), (3600, 1230), (4100, 0), (7200, 3060)], "invalid"),
        ([(0, 0), (7200, 3500)], "mismatch"),
        ([(0, 0), (7200, 0)], "mismatch"),
        ([(600, 0), (7200, 3060)], "invalid"),
    ],
)
def test_meter_checks(monkeypatch, tmp_path, points, status):
    rows = history()
    rows["sensor.production"] = samples("Wh", *points)
    day = read(monkeypatch, tmp_path, rows)
    assert day["meters"][0]["status"] == status
    assert day["arrays"][0]["kwh"] == pytest.approx(2.04 if status == "matched" else 2)


def test_per_inverter_and_live(monkeypatch, tmp_path):
    opts = dict(
        site(),
        panel_inverter="Other",
        inverter_topology="parallel",
        extra_inverters=[{"name": "Other", "entity_pv_counter": "sensor.other"}],
    )
    rows = history()
    rows["sensor.other"] = samples("kWh", (0, 20), (7200, 22.04))
    live = read(monkeypatch, tmp_path, rows, opts, START + timedelta(hours=3))
    assert live["arrays"][0]["kwh"] == pytest.approx(2)
    day = read(monkeypatch, tmp_path, rows, opts)
    assert [a["kwh"] for a in day["arrays"]] == pytest.approx([2.04, 1])
    assert [m["status"] for m in day["meters"]] == ["mismatch", "matched"]


@pytest.mark.parametrize("date,count", [("2026-03-29", 23), ("2026-10-25", 25)])
def test_dst(monkeypatch, tmp_path, date, count):
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    monkeypatch.setattr(pipeline, "fetch_history", lambda *args: {})
    monkeypatch.setattr(pipeline, "fetch_statistics", lambda *args: {})
    day = energy.report(
        dict(site(), time_zone="Europe/Berlin"), date, 1, datetime(2026, 12, 1, tzinfo=UTC)
    )["days"][0]
    assert len(day["labels"]) == len(set(day["labels"])) == count


def test_counter_bindings():
    assert discovery.ENTITY_ITEMS["entity_pv_counter"][0] == "total_production_sensor"
    assert pipeline.validate_options({"entity_pv_counter": "12"})
    with pytest.raises(ValueError):
        settings_lists.extra_inverters([{"name": "B", "entity_pv_counter": "switch.bad"}])
    with pytest.raises(ValueError):
        settings_lists.check_topology(
            dict(
                site(),
                inverter_topology="parallel",
                extra_inverters=[
                    {
                        "name": "B",
                        "entity_pv_power": "sensor.b",
                        "entity_pv_counter": "sensor.production",
                    }
                ],
            )
        )


def test_statistics_only_when_units_verified_and_never_corrected(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    rows = history()
    rows.pop("sensor.east")
    monkeypatch.setattr(pipeline, "fetch_history", lambda *args: rows)
    means = [
        {"start": (START + timedelta(hours=i)).isoformat(), "mean": 2000 if i == 1 else 0}
        for i in range(24)
    ]
    monkeypatch.setattr(pipeline, "fetch_statistics", lambda *args: {"sensor.east": means})
    for unit in ("V", "W"):
        monkeypatch.setattr(
            pipeline,
            "ha_get",
            lambda *args, u=unit, **kwargs: {"attributes": {"unit_of_measurement": u}},
        )
        day = energy.report(site(), "yesterday", 1, NOW)["days"][0]
        east = day["arrays"][0]
        if unit == "W":
            assert east["estimated"] and east["kwh"] == 2
            assert day["meters"][0]["status"] == "estimated"
        else:
            assert east["kwh"] is None and day["partial"]


def test_prior_recorder_day_after_empty_day(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    monkeypatch.setattr(
        pipeline,
        "fetch_history",
        lambda start, end, ids: history() if end == START + timedelta(days=1) else {},
    )
    monkeypatch.setattr(pipeline, "fetch_statistics", lambda *args: {})
    result = energy.report(site(), "2026-06-11", 2, NOW + timedelta(days=1))
    assert result["days"][0]["meters"][0]["status"] == "matched"
    assert result["days"][1]["partial"]


def test_no_meter_and_minimal_recorder(monkeypatch, tmp_path):
    rows = history()
    for channel in rows.values():
        for state in channel[1:-1]:
            state.pop("attributes")
    day = read(monkeypatch, tmp_path, rows, dict(site(), entity_pv_counter=""))
    assert day["meters"][0]["status"] == "unwired"
    assert day["arrays"][0]["kwh"] == pytest.approx(2)


def test_bad_request_and_setup(monkeypatch):
    monkeypatch.setattr(pipeline, "fetch_history", lambda *_: pytest.fail("should not contact HA"))
    assert energy.report({})["status"] == "setup"
    assert energy.report(dict(site(), panel_mppt="sensor.west"))["status"] == "wiring"
    for selected, days in [("2026-06-14", 1), ("bad", 1), ("", 0), ("", 31)]:
        with pytest.raises(ValueError):
            energy.report(site(), selected, days, NOW)


def test_meter_cannot_be_export_or_pv_power(monkeypatch):
    opts = dict(site(), entity_export_counter="sensor.export", entity_pv_power="sensor.station")
    monkeypatch.setattr(pipeline, "options", lambda: opts)
    monkeypatch.setattr(pipeline, "fetch_history", lambda *_: {})
    for meter in ("sensor.export", "sensor.station", "sensor.east"):
        assert "entity_pv_counter" in pipeline.validate_options({"entity_pv_counter": meter})
        assert energy.report(dict(opts, entity_pv_counter=meter), now=NOW)["status"] == "wiring"


def test_ha_discovery_prefers_total_production():
    rows = [
        {
            "config_entry_id": "id",
            "platform": "solarman",
            "unique_id": "id_" + key + "_sensor",
            "entity_id": "sensor." + sensor,
        }
        for key, sensor in [("today_production", "day"), ("total_production", "all")]
    ]
    assert discovery._discover_one(rows, {}, None)["found"]["entity_pv_counter"] == "sensor.all"
    assert discovery._discover_one(rows[:1], {}, None)["found"]["entity_pv_counter"] == "sensor.day"


def test_half_hour_boundary_statistics():
    hours = [START + timedelta(minutes=30)]
    stats = [
        {"start": (START + timedelta(hours=i)).isoformat(), "mean": watts}
        for i, watts in enumerate((1200, 2200))
    ]
    assert energy._statistics(stats, hours, set(hours))["kwh"] == pytest.approx(1.7)


def test_closed_day_zero_at_night_no_daylight_samples(monkeypatch, tmp_path):
    rows = history()
    rows["sensor.east"] = samples("W", (0, 0), (3600, "unavailable"), (23 * 3600, 0))
    day = read(monkeypatch, tmp_path, rows, dict(site(), latitude=45, longitude=0))
    assert day["partial"]
    assert day["arrays"][0]["raw"] is None


def test_daylight_trace_five_second_power_and_coarse_meter(monkeypatch, tmp_path):
    """HA stores transitions only. Known triangular profiles give exact totals."""
    rows = {}
    for sensor, peak in [("sensor.east", 4000), ("sensor.west", 2000)]:
        points = [(0, 0)]
        for elapsed in range(0, 12 * 3600, 5):
            # Symmetric quantized triangular profiles with a 6-hour ramp.
            power = round(peak * (1 - abs(elapsed / 21600 - 1)))
            if power != points[-1][1]:
                points.append((6 * 3600 + elapsed, power))
        rows[sensor] = samples("W", *points, (18 * 3600, 0))
    rows["sensor.production"] = samples("kWh", (-300, 1024.3), (18 * 3600, 1060.6))
    day = read(monkeypatch, tmp_path, rows, dict(site(), latitude=45, longitude=0))
    assert [a["raw"] for a in day["arrays"]] == pytest.approx([24, 12], abs=0.001)
    assert sum(a["kwh"] for a in day["arrays"]) == pytest.approx(36.3)
    assert day["meters"][0]["status"] == "matched"


def test_api_includes_limited_hours_and_ignores_missing_audit(monkeypatch, tmp_path):
    import main

    original = energy.report
    monkeypatch.setattr(energy, "report", lambda opts, day, count: original(opts, day, count, NOW))
    monkeypatch.setattr(main, "DATA", tmp_path)
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    monkeypatch.setattr(pipeline, "options", site)
    monkeypatch.setattr(pipeline, "fetch_history", lambda *args: history())
    handler = object.__new__(main.Handler)
    handler.path = "/api/array_energy?date=2026-06-10"
    responses = []
    handler._json = lambda status, body: responses.append((status, body))
    audit = tmp_path / "hourly_audit.jsonl"
    audit.write_text(
        '{"start_utc":"2026-06-10T01:00:00Z","pv_filter":"possible_curtailment","solar_elevation_deg":42}\n'
    )
    main.Handler.do_GET(handler)
    code, result = responses.pop()
    assert code == 200
    assert result["limited"] == ["2026-06-10"]
    assert result["days"][0]["arrays"][0]["raw"] == pytest.approx(2)
    audit.write_text("")
    main.Handler.do_GET(handler)
    code, partial = responses.pop()
    assert code == 200 and partial["days"] == result["days"]
    handler.path = "/api/array_energy?days=999"
    main.Handler.do_GET(handler)
    assert responses.pop()[0] == 400
