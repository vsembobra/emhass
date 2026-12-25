"""Backup power, whole-site metering and optional fixed-power appliances."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path[:0] = [str(ADDON / "app"), str(ADDON / "src")]

import energy_history  # noqa: E402
import learning  # noqa: E402
import pipeline  # noqa: E402
import power_flow  # noqa: E402
import settings_lists  # noqa: E402

from tests.test_addon_pipeline_run import default_options  # noqa: E402


def test_infrequent_non_backup_load_is_not_a_whole_house():
    audit = pd.DataFrame(
        {
            "load_kw": [0.6] * 95 + [6.6] * 4 + [0.6],
            "critical_load_kw": [0.59] * 100,
            "raw_grid_status": ["up"] * 99 + ["outage"],
            "load_filter": ["keep"] * 99 + ["grid_quality"],
        }
    )
    assert not learning.whole_house_on_backup(audit)
    assert not learning.load_target_mask(audit).iloc[-1]
    assert learning.actual_series(audit, "load").iloc[-2] == 6.6
    audit.attrs["backup_layout"] = "flexible"
    assert learning.actual_series(audit, "load").iloc[-2] == 0.59
    assert audit.load_kw.iloc[-2] == 6.6
    audit.attrs["backup_layout"] = "whole"
    assert learning.whole_house_on_backup(audit)


def test_separate_ups_is_authoritative_and_never_adds_to_total():
    opts = default_options()
    s = power_flow.Sensors(opts)
    s.states = {
        opts["entity_load_power"]: "8000",
        opts["entity_critical_load_power"]: "1330",
        opts["entity_grid_status"]: "on",
    }
    v = s.values()
    assert (v["home"], v["backup"], v["non_backup"]) == (8, 1.33, 6.67)
    s.states[opts["entity_grid_status"]] = "off"
    assert s.values()["non_backup"] == 0
    s.states[opts["entity_grid_status"]] = "on"
    s.states[opts["entity_critical_load_power"]] = "unavailable"
    assert s.values()["backup"] is None and s.values()["non_backup"] is None


def test_no_ct_no_separate_ups():
    opts = default_options()
    opts["entity_critical_load_power"] = opts["entity_load_power"]
    s = power_flow.Sensors(opts)
    s.states = {opts["entity_load_power"]: "500"}
    assert s.values()["backup"] == 0.5
    assert s.values()["non_backup"] is None


def test_phase_ct_signed_and_all_required():
    opts = dict(
        default_options(),
        ct_power_pairs="sensor.e1 sensor.i1, sensor.e2 sensor.i2, sensor.e3 sensor.i3",
    )
    opts["entity_critical_load_power"] = opts["entity_load_power"]
    s = power_flow.Sensors(opts)
    s.states = {
        opts["entity_load_power"]: "8000",
        opts["entity_grid_status"]: "on",
        "sensor.e1": "7",
        "sensor.i1": "-2283",
        "sensor.e2": "9",
        "sensor.i2": "-2103",
        "sensor.e3": "5",
        "sensor.i3": "-2258",
    }
    v = s.values()
    assert v["non_backup"] == 6.665
    assert v["backup"] == 1.335
    assert v["phases"] == [2.29, 2.112, 2.263]
    del s.states["sensor.e1"]
    assert s.values()["backup"] is None
    s.states[opts["entity_grid_status"]] = "off"
    assert s.values()["backup"] == 8


def test_energy_breakdown_never_invents_coverage_or_changes_total():
    start = datetime(2026, 12, 22, 10, tzinfo=UTC)
    archive = {
        start: {"load_kw": 4, "critical_load_kw": 1},
        start + timedelta(hours=1): {"load_kw": 3, "critical_load_kw": 2},
    }
    totals = {"home": 6.7, "home_s": 7200, "seconds": 7200}
    measured = energy_history.backup_split(archive, totals, [start, start + timedelta(hours=1)])
    assert measured["backup"] + measured["non_backup"] == pytest.approx(6.7)
    assert measured["backup"] == pytest.approx(6.7 * 3 / 7)
    assert totals["home"] == 6.7
    del archive[start]
    assert energy_history.backup_split(archive, totals, [start, start + timedelta(hours=1)]) is None


def test_fixed_power_survives_a_cloud_but_protects_the_plan():
    import load_control as lc

    row = {
        "mode": "surplus",
        "name": "Boiler",
        "entity": "climate.boiler",
        "power_kw": 6,
        "hours": 2,
        "delay_s": 60,
        "min_soc": 50,
        "battery_kwh": 1,
        "cooldown_s": 600,
    }
    t = datetime(2026, 1, 1, 10, tzinfo=UTC)
    site = {"home": 1, "solar": 6, "grid": 0, "battery": -5, "soc": 90, "grid_state": "on"}
    plan = {
        "floor": 60,
        "target": 85,
        "limit": 8,
        "capacity": 30,
        "efficiency": 0.95,
        "curtailed": 0,
    }
    state = {}

    def step(sec, running=False, **updates):
        return lc.decide(row, state, t + timedelta(seconds=sec), site | updates, plan, running)[
            "reason"
        ]

    for sec in (0, 15, 30, 45):
        assert step(sec) == "waiting"
    assert step(60) == "start"
    assert step(75, True, home=7, solar=2, battery=5) == "bridge"
    assert step(90, True, home=7, solar=7, battery=0) == "running"
    assert step(105, True, home=7, solar=3, battery=4, soc=60) == "reserve"
    assert step(120, True, grid_state="off") == "grid"
    assert step(135, True, battery=None) == "missing"
    assert step(150, True, home=7, battery=1, grid=2) == "import"
    state["used"] = 1
    assert step(165, True, battery=2) == "budget"
    assert step(180) == "budget"


def test_no_ct_boiler_does_not_start_at_night_or_charge_from_grid():
    import load_control as lc

    item = {"mode": "observe", "power_kw": 6, "hours": 2}
    t = datetime(2026, 1, 1, 10, tzinfo=UTC)
    site = {"home": 1, "solar": 0, "grid": 7, "battery": -6, "soc": 90, "grid_state": "on"}
    plan = {
        "floor": 40,
        "target": 70,
        "limit": 10,
        "capacity": 30,
        "efficiency": 0.95,
        "curtailed": 0,
    }
    for updates in (
        {},
        {"grid": 0, "solar": 1, "battery": 0},
        {"soc": None},
        {"grid_state": "unknown"},
    ):
        s = {}
        for i in range(25):
            assert (
                lc.decide(item, s, t + timedelta(seconds=i * 15), site | updates, plan, False)[
                    "reason"
                ]
                != "start"
            )


def test_appliance_modes_and_duplicate_controls():
    row = {
        "name": "Heater",
        "power_kw": 6,
        "hours": 2,
        "entity": "climate.heater",
        "mode": "surplus",
    }
    assert settings_lists.deferrable_loads([row])[0]["mode"] == "surplus"
    for bad in (
        [row, row],
        [row | {"entity": "sensor.x"}],
        [row | {"battery_kwh": -1}],
        [row | {"cooldown_s": 0}],
    ):
        with pytest.raises(ValueError):
            settings_lists.deferrable_loads(bad)


@pytest.fixture()
def appliance(monkeypatch, tmp_path):
    import load_control as lc

    now = datetime(2026, 1, 1, 10, tzinfo=UTC)
    row = {
        "name": "Heater",
        "mode": "surplus",
        "entity": "climate.boiler",
        "power_kw": 6,
        "hours": 2,
        "delay_s": 30,
        "cooldown_s": 60,
    }
    opts = dict(default_options(), time_zone="UTC", deferrable_loads=[row])
    report = {
        "issue_utc": now.isoformat(),
        "data": {
            "battery_limits": {
                "capacity_kwh": 34,
                "min_soc_pct": 20,
                "discharge_efficiency": 0.97,
                "max_discharge_kw": 10,
            }
        },
        "advisory": {
            "recommended_floor_soc": 0.35,
            "current_floor_soc": 0.2,
            "floor_profile": [{"floor_soc": 0.4}] * 24,
            "optimizer": {"soc_opt": [0.85] * 24},
        },
    }
    site = {"grid_state": "on", "home": 1, "solar": 8, "battery": -7, "soc": 92, "grid": 0}
    target = {
        "state": "off",
        "last_changed": now.isoformat(),
        "attributes": {"hvac_modes": ["heat", "off"]},
    }
    calls = []

    def service(domain, service, payload, **kwargs):
        calls.append((domain, service, payload))
        target.update(state=payload.get("hvac_mode", service[5:]), last_changed=clock.isoformat())

    monkeypatch.setattr(pipeline, "ha_service", service)
    monkeypatch.setattr(pipeline, "ha_get", lambda *a, **kw: target)
    path = tmp_path / "state.json"
    c = lc.Controller(path)
    clock = now

    def step(seconds, restart=False, **change):
        nonlocal c, clock
        if restart:
            c = lc.Controller(path)
        clock = now + timedelta(seconds=seconds)
        out = c.tick(opts, lambda: report, clock, site | change)
        return out[0]["reason"] if out else None

    return step, row, calls, target, opts, report


def test_control_ack_restart_cooldown_and_disabled(appliance):
    step, row, calls, target, opts, report = appliance
    assert [step(t) for t in (0, 15, 30)] == ["waiting", "waiting", "start"]
    assert calls == [
        ("climate", "set_hvac_mode", {"entity_id": row["entity"], "hvac_mode": "heat"})
    ]
    assert step(45, restart=True, battery=5, solar=2, home=7) == "bridge"
    assert step(60, grid_state="off") == "grid"
    assert calls[-1][-1]["hvac_mode"] == "off"
    assert step(75) == "cooldown"
    assert step(120) == "cooldown"
    for t in (135, 150, 165, 180):
        step(t)
    assert len(calls) == 3
    opts["deferrable_loads"] = []
    assert step(195) == "disabled"
    assert step(210) == "cooldown"
    assert step(225) is None
    assert len(calls) == 4


def test_never_stop_a_manual_device_or_start_in_observe(appliance):
    step, row, calls, target, opts, report = appliance
    target["state"] = "heat"
    assert step(0, grid_state="off") == "manual"
    row["mode"] = "observe"
    target["state"] = "off"
    for t in (15, 30, 45):
        step(t)
    assert step(60) == "start"
    assert not calls
    row["mode"] = "recommend"
    assert step(75) is None


def test_switch_schedule_one_at_a_time_and_user_override(appliance):
    step, row, calls, target, opts, report = appliance
    row.update(entity="switch.heater", mode="schedule")
    assert step(0) == "window"
    report["advisory"]["deferrable"] = [
        {"name": row["name"], "sunny": True, "start_utc": report["issue_utc"], "energy_kwh": 12}
    ]
    opts["deferrable_loads"].append(row | {"entity": "switch.second", "mode": "surplus"})
    assert [step(t) for t in (15, 30, 45, 60)] == ["waiting", "waiting", "start", "running"]
    assert calls == [("switch", "turn_on", {"entity_id": "switch.heater"})]
    opts["deferrable_loads"].pop()
    target.update(last_changed="2026-01-01T10:01:10+00:00")
    assert step(75, soc=20) == "manual"
    assert len(calls) == 1


def test_persistent_deficit_and_stale_plan(appliance):
    step, row, calls, target, opts, report = appliance
    assert step(-1) == "plan"
    for t in (0, 15, 30):
        step(t)
    for t in range(45, 225, 15):
        assert step(t, battery=3, solar=4, home=7) == "bridge"
    assert step(225, battery=3, solar=4, home=7) == "deficit"
    assert len(calls) == 2
    assert step(86400) == "plan"


@pytest.mark.parametrize("phase,expect", [(-1800, 1.2), (None, 5), (900, 5)])
def test_recorder_and_long_term_stats_require_every_signed_phase(phase, expect):
    opts = default_options()
    opts.update(
        entity_critical_load_power=opts["entity_load_power"],
        ct_power_pairs="sensor.e1 sensor.i1,sensor.e2 sensor.i2",
    )
    ent = pipeline.resolve_entities(opts)
    at = datetime(2026, 5, 1, 8, tzinfo=UTC)
    values = {
        opts["entity_load_power"]: 5000,
        "sensor.e1": 0,
        "sensor.i1": phase,
        "sensor.e2": 0,
        "sensor.i2": -2000,
    }
    history = {
        k: [{"state": str(v), "last_changed": at.isoformat()}]
        for k, v in values.items()
        if v is not None
    }
    stats = {k: [{"start": at.isoformat(), "mean": v}] for k, v in values.items() if v is not None}
    for row in (
        pipeline.build_audit_rows(history, [at], 45, 34, ent)[0],
        pipeline.statistics_rows(stats, [at], ent, 45, 34)[0],
    ):
        assert row["critical_load_kw"] == pytest.approx(expect)
        assert bool(row.get("backup_uncertain")) == (expect == 5)
        assert row["load_kw"] == 5


def test_live_power_rejects_stale_constant_or_wrong_units(monkeypatch):
    import load_control as lc

    opts = default_options()
    at = datetime(2026, 5, 1, 8, tzinfo=UTC)
    readings = {
        opts[key]: {
            "last_reported": at.isoformat(),
            "state": str(value),
            "attributes": {"unit_of_measurement": unit},
        }
        for key, value, unit in [
            ("entity_load_power", 1000, "W"),
            ("entity_grid_status", "on", None),
            ("entity_battery_power", -6000, "W"),
            ("entity_grid_power", 0, "W"),
            ("entity_battery_soc", 95, "%"),
            ("entity_pv_power", 7000, "W"),
        ]
    }
    monkeypatch.setattr(pipeline, "ha_get", lambda path, **kw: readings[path.split("/")[-1]])
    assert lc.live_power(opts, at)["battery"] == -6
    assert not lc.live_power(opts, at + timedelta(minutes=4))
    readings[opts["entity_load_power"]]["attributes"]["unit_of_measurement"] = "kW"
    assert not lc.live_power(opts, at)
    opts["entity_load_power"] = "1000"
    assert not lc.live_power(opts, at)


def test_panel_keeps_fixed_power_controls_and_validates_wiring(monkeypatch, tmp_path):
    from tests.test_addon_options import _patch_supervisor

    opts = default_options()
    opts["entity_critical_load_power"] = opts["entity_load_power"]
    sent = _patch_supervisor(monkeypatch, tmp_path, opts)
    assert pipeline.validate_options({"backup_layout": "partial"})
    row = {
        "name": "Котёл",
        "mode": "observe",
        "entity": "climate.boiler",
        "power_kw": 6,
        "hours": 2,
        "min_soc": 60,
        "battery_kwh": 1,
        "delay_s": 180,
        "cooldown_s": 900,
        "window": "09:00-16:00",
    }
    changes = {
        "backup_layout": "flexible",
        "ct_power_pairs": "sensor.e1 sensor.i1",
        "deferrable_loads": [row],
    }
    assert not pipeline.validate_options(changes)
    pipeline.update_options(changes)
    assert sent["body"]["options"]["deferrable_loads"] == [row]
    assert pipeline.options()["ct_power_pairs"] == changes["ct_power_pairs"]


def test_controller_keeps_unconfirmed_stops_and_retries(appliance, monkeypatch):
    step, row, calls, target, opts, report = appliance
    for t in (0, 15, 30, 45):
        step(t)

    def failed(*args, **kwargs):
        calls.append(args)
        raise TimeoutError

    monkeypatch.setattr(pipeline, "ha_service", failed)
    assert step(60, soc=20) == "device"
    assert step(75, restart=True) == "reserve"
    assert step(90) == "reserve"
    assert len(calls) == 2
    assert step(105) == "device"
    assert calls[-1][-1]["hvac_mode"] == "off"
    assert len(calls) == 3


def test_no_starts_without_a_stored_intent_and_stop_even_when_disk_full(appliance, monkeypatch):
    import data_store

    step, row, calls, target, opts, report = appliance

    def full(*args):
        raise OSError("disk full")

    for t in (0, 15):
        step(t)
    with monkeypatch.context() as patch:
        patch.setattr(data_store, "write_json", full)
        assert step(30) == "device"
        assert not calls
    for t in (45, 60, 75, 90):
        step(t)
    assert len(calls) == 1
    monkeypatch.setattr(data_store, "write_json", full)
    assert step(105, grid_state="off") == "device"
    assert calls[-1][-1]["hvac_mode"] == "off"


def test_zero_budget_and_end_of_window(appliance):
    step, row, calls, target, opts, report = appliance
    row.update(window="09:00-10:02", battery_kwh=0)
    assert step(0) == "window"
    row.update(window="09:00-11:00")
    for t in (15, 30, 45):
        assert step(t, solar=6, battery=-5) == "shortfall"
    assert not calls
    for t in (60, 75, 90):
        step(t)
    assert len(calls) == 1
    assert step(105, home=7, solar=6, battery=1) == "budget"
    assert len(calls) == 2


def test_model_trained_for_only_ups_not_reused_for_total(tmp_path):
    import retrain

    folder = tmp_path / "load_quantiles_v1"
    folder.mkdir()
    site = {"backup_layout": "flexible"}
    retrain._write_inverter_set(folder, site)
    assert not retrain._other_set(folder, site)
    assert retrain._other_set(folder, {"backup_layout": "auto"})
    assert pipeline.bundle_load_basis(folder) == "flexible"
