"""Writing the plan into several inverters (one shared battery)."""

import sys
from pathlib import Path

import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import pipeline  # noqa: E402

from tests.test_addon_multi_state import _setup  # noqa: E402
from tests.test_addon_pipeline_run import (  # noqa: E402, F401
    DEYE_OPTIONS,
    _write_outages,
    fake_site,
)

MASTER = "number.inverter_program_"
SLAVE = "number.i2_program_"


@pytest.fixture
def site(fake_site, monkeypatch):  # noqa: F811
    """fake_site that logs writes, read-backs and pauses in one ordered list.

    `ignore[entity] = k` makes the device drop the next k writes to it
    (HA accepts the call, the value stays).
    """
    events: list[tuple] = []
    ignore: dict[str, int] = {}
    inner = pipeline.ha_service
    readback = pipeline.readback_ok

    def service(domain, name, payload):
        if domain == "persistent_notification":
            return inner(domain, name, payload)
        entity = payload["entity_id"]
        events.append(("write", entity, payload.get("value", payload.get("option", name))))
        if ignore.get(entity, 0) > 0:
            ignore[entity] -= 1
            return None
        return inner(domain, name, payload)

    def read(entity, expected, step_pct):
        events.append(("read", entity))
        return readback(entity, expected, step_pct)

    monkeypatch.setattr(pipeline, "ha_service", service)
    monkeypatch.setattr(pipeline, "readback_ok", read)
    monkeypatch.setattr(pipeline.time, "sleep", lambda seconds: events.append(("sleep", seconds)))
    fake_site["events"] = events
    fake_site["ignore"] = ignore
    return fake_site


def _independent(site, **overrides):
    _setup(site, "independent")
    site["setup"](apply_mode=True, **overrides)


def _writes(site, prefix):
    return {e[1]: e[2] for e in site["events"] if e[0] == "write" and e[1].startswith(prefix)}


def _zone_values(writes, prefix):
    return {int(entity.removeprefix(prefix).split("_")[0]): value for entity, value in writes.items()}


def test_parallel_writes_master_only(site):
    _setup(site, "parallel")
    site["setup"](apply_mode=True)
    report = pipeline.run()
    assert _writes(site, MASTER), report["notification"]
    assert not [e for e in site["events"] if e[0] == "write" and ".i2_" in e[1]]
    assert not [line for line in report["advisory"]["applied"] if line.startswith("Инвертор")]
    assert [e for e in site["events"] if e[0] == "sleep"] == [("sleep", 3)]


def test_independent_writes_same_targets_to_all(site):
    _independent(site)
    report = pipeline.run()
    master = _zone_values(_writes(site, MASTER), MASTER)
    slave = _zone_values(_writes(site, SLAVE), SLAVE)
    assert master, report["notification"]
    assert master == slave
    assert not report["advisory"]["apply_errors"]
    # The add-on never writes zone times.
    assert not [e for e in site["events"] if e[0] == "write" and e[1].startswith("time.")]
    # One pass: every write (master first), one pause, then every read-back.
    kinds = [e[0] for e in site["events"]]
    first_read = kinds.index("read")
    assert kinds.count("sleep") == 1 and kinds.index("sleep") == first_read - 1
    assert "write" not in kinds[first_read:]
    writes = [e[1] for e in site["events"] if e[0] == "write"]
    assert all(w.startswith(MASTER) for w in writes[: len(master)])
    assert all(w.startswith(SLAVE) for w in writes[len(master):])
    applied = report["advisory"]["applied"]
    assert len(applied) == 2 * len(master)
    assert sum(line.startswith("Инвертор 1: зона ") for line in applied) == len(master)
    assert sum(line.startswith("Инвертор 2: зона ") for line in applied) == len(master)
    # The summary names each zone once, for the whole set.
    written = next(line for line in report["summary"].splitlines() if line.startswith("• Записал"))
    assert "Инвертор" not in written
    assert pipeline._last_apply_utc() is not None


def test_lagging_inverter_catches_up(site):
    _independent(site, apply_min_interval_hours=0)
    pipeline.run()
    targets = _zone_values(_writes(site, MASTER), MASTER)
    assert targets
    n, target = max(targets.items(), key=lambda kv: kv[1])
    site["states"][f"{SLAVE}{n}_soc"] = str(target - 10)  # two steps behind
    site["events"].clear()
    report = pipeline.run()
    assert not _writes(site, MASTER), report["notification"]
    assert _writes(site, SLAVE) == {f"{SLAVE}{n}_soc": target}
    applied = report["advisory"]["applied"]
    assert len(applied) == 1 and applied[0].startswith(f"Инвертор 2: зона {n} ")


def test_unconfirmed_write_retried_once_and_confirmed(site):
    _independent(site)
    site["states"][f"{SLAVE}3_soc"] = "0"  # below min SOC: zone 3 is written
    site["ignore"][f"{SLAVE}3_soc"] = 1
    report = pipeline.run()
    assert not report["advisory"]["apply_errors"]
    assert any(line.startswith("Инвертор 2: зона 3 ") for line in report["advisory"]["applied"])
    events = site["events"]
    kinds = [e[0] for e in events]
    sleeps = [i for i, k in enumerate(kinds) if k == "sleep"]
    assert len(sleeps) == 2
    # Retry after the first read-back, only the unconfirmed write, then one read.
    assert [e[:2] for e in events[sleeps[0] + 1:]] == [
        *[("read", e[1]) for e in events[: sleeps[0]] if e[0] == "write"],
        ("write", f"{SLAVE}3_soc"),
        ("sleep", 3),
        ("read", f"{SLAVE}3_soc"),
    ]


def test_unconfirmed_write_retried_once_then_reported(site):
    _independent(site)
    site["states"][f"{SLAVE}3_soc"] = "0"
    site["ignore"][f"{SLAVE}3_soc"] = 2
    report = pipeline.run()
    assert report["advisory"]["apply_errors"] == ["Инвертор 2: зона 3 (запись не подтверждена)"]
    slave3 = [e for e in site["events"] if e[0] == "write" and e[1] == f"{SLAVE}3_soc"]
    assert len(slave3) == 2  # one retry, no more
    # The master keeps what was confirmed: no second write, no rollback.
    master = [e[1] for e in site["events"] if e[0] == "write" and e[1].startswith(MASTER)]
    assert master and len(master) == len(set(master))
    for entity, value in _writes(site, MASTER).items():
        assert float(site["states"][entity]) == float(value)
    assert sum(line.startswith("Инвертор 1: зона ") for line in report["advisory"]["applied"]) == len(master)
    assert "Инвертор 2: зона 3 (запись не подтверждена)" in report["summary"]


def test_single_apply_never_retries(site):
    site["setup"](apply_mode=True)
    for n in range(1, 7):
        site["ignore"][f"{MASTER}{n}_soc"] = 1
    report = pipeline.run()
    writes = [e[1] for e in site["events"] if e[0] == "write"]
    assert writes and len(writes) == len(set(writes))
    assert [e for e in site["events"] if e[0] == "sleep"] == [("sleep", 3)]
    errors = report["advisory"]["apply_errors"]
    assert errors and all(e.startswith("зона ") and e.endswith("(запись не подтверждена)") for e in errors)


def test_independent_flags_use_each_inverters_entity(site):
    for n in range(1, 7):
        site["states"][f"switch.inverter_program_{n}_charging"] = "on"
        entity = f"select.i2_program_{n}_charging"
        site["states"][entity] = "Grid"
        site["attributes"][entity] = {"options": DEYE_OPTIONS}
    _setup(site, "independent", tou_grid_charge_entity_template="select.i2_program_{n}_charging")
    site["setup"](
        apply_mode=True,
        tariff_enabled=True,
        tariff_cheap_windows="23:00-07:00",
        tou_grid_charge_entity_template="switch.inverter_program_{n}_charging",
    )
    report = pipeline.run()
    switches = {e[1] for e in site["events"] if e[0] == "write" and e[1].startswith("switch.")}
    selects = {e[1]: e[2] for e in site["events"] if e[0] == "write" and e[1].startswith("select.")}
    assert "switch.inverter_program_3_charging" in switches
    assert selects["select.i2_program_3_charging"] == "Disabled"  # its own option name
    assert {n.removeprefix("switch.inverter_program_") for n in switches} == {
        n.removeprefix("select.i2_program_") for n in selects
    }
    assert any(line.startswith("Инвертор 2: заряд из сети зона 3: Disabled") for line in report["advisory"]["applied"])
    assert not report["advisory"]["apply_errors"]


def _independent_switches(site, **overrides):
    for n in range(1, 7):
        site["states"][f"switch.inverter_program_{n}_charging"] = "on"
        site["states"][f"switch.i2_program_{n}_charging"] = "on"
    _setup(site, "independent", tou_grid_charge_entity_template="switch.i2_program_{n}_charging")
    site["setup"](
        apply_mode=True,
        tariff_enabled=True,
        tariff_cheap_windows="23:00-07:00",
        tou_grid_charge_entity_template="switch.inverter_program_{n}_charging",
        **overrides,
    )


@pytest.mark.parametrize("state", ["unavailable", "unknown"])
def test_unreadable_flag_of_any_inverter_blocks_every_write(site, state):
    _independent_switches(site)
    site["states"]["switch.i2_program_3_charging"] = state
    report = pipeline.run()
    assert not [e for e in site["events"] if e[0] == "write"]
    notes = report["data"]["inverter_state_fallback"]
    assert "Инвертор 2: флаг заряда из сети, зона [3] недоступен" in notes
    assert any("запись пропущена" in e for e in report["advisory"]["apply_errors"])


def test_unreadable_master_flag_blocks_every_write(site):
    _independent_switches(site)
    site["states"]["switch.inverter_program_2_charging"] = "unavailable"
    site["states"]["switch.inverter_program_5_charging"] = "unknown"
    report = pipeline.run()
    assert not [e for e in site["events"] if e[0] == "write"]
    assert "Инвертор 1: флаг заряда из сети, зоны [2, 5] недоступны" in report["data"]["inverter_state_fallback"]


def test_flag_template_on_some_inverters_only_blocks_every_write(site):
    """Options edited outside the add-on's settings page skip the save check."""
    for n in range(1, 7):
        site["states"][f"switch.inverter_program_{n}_charging"] = "on"
    _independent(
        site,
        tariff_enabled=True,
        tariff_cheap_windows="23:00-07:00",
        tou_grid_charge_entity_template="switch.inverter_program_{n}_charging",
    )
    report = pipeline.run()
    assert not [e for e in site["events"] if e[0] == "write"]
    notes = report["data"]["inverter_state_fallback"]
    assert "шаблон флага заряда из сети задан не у всех инверторов" in notes


def test_lagging_flag_catches_up(site):
    _independent_switches(site, apply_min_interval_hours=0)
    pipeline.run()
    assert _writes(site, "switch.i2_") and _writes(site, "switch.inverter_")
    assert site["states"]["switch.i2_program_3_charging"] == "off"  # expensive hours
    site["states"]["switch.i2_program_3_charging"] = "on"  # the slave fell behind
    site["events"].clear()
    report = pipeline.run()
    assert not _writes(site, "switch.inverter_"), report["notification"]
    assert _writes(site, "switch.i2_") == {"switch.i2_program_3_charging": "turn_off"}
    assert site["states"]["switch.i2_program_3_charging"] == "off"
    applied = report["advisory"]["applied"]
    assert len(applied) == 1 and applied[0].startswith("Инвертор 2: заряд из сети зона 3: off")
    assert not report["advisory"]["apply_errors"]


def test_throttled_reserve_lift_is_decided_per_inverter(site):
    _independent(site)
    pipeline.run()  # quiet period: the full write
    first = pipeline._last_apply_utc()
    _write_outages(site["data"], [9, 6, 3, 1], hours=4.0)
    site["setup"](priority_mode="resilience")
    for n in range(1, 7):
        site["states"][f"{MASTER}{n}_soc"] = "100"  # already above any reserve
        site["states"][f"{SLAVE}{n}_soc"] = "10"  # below the new reserve
    site["events"].clear()
    report = pipeline.run()
    # 100 % against 10 %: the inverters disagree on every zone, so each zone
    # goes to the plan on both at once, not only up to the reserve.
    master, slave = _zone_values(_writes(site, MASTER), MASTER), _zone_values(_writes(site, SLAVE), SLAVE)
    assert slave and all(float(v) > 10 for v in slave.values()), report["notification"]
    assert master and all(slave[n] == v for n, v in master.items())  # one plan
    assert set(slave) - set(master) == {n for n, v in slave.items() if v == 100}  # master already there
    assert sum("— выравниваю" in line for line in report["summary"].splitlines()) == 6
    assert pipeline._last_apply_utc() == first
    # Zones that agree keep the throttle: the reserve lift is decided per inverter.
    ent = pipeline.resolve_entities(pipeline.options())
    programs = {
        0: [{"n": 1, "from": "00:00", "soc_pct": 100.0}],
        1: [{"n": 1, "from": "00:00", "soc_pct": 10.0}],
    }
    items, deferred = pipeline.write_targets(ent, programs, {1: 30}, [], 5, pipeline.options(), {1: 25})
    assert [(i["entity"], i["expected"]) for i in items] == [(f"{SLAVE}1_soc", 25.0)]
    assert deferred == 1


def _skipped(report) -> bool:
    return any(e.startswith("запись пропущена") for e in report["advisory"]["apply_errors"])


def test_supervisor_options_with_blank_extra_templates_still_plan(site):
    """Options saved in the Supervisor tab skip the panel's topology check."""
    _setup(site, "independent", tou_soc_entity_template="", tou_time_entity_template="")
    site["setup"](apply_mode=True)
    report = pipeline.run()
    assert report["advisory"]["programs"]
    assert report["advisory"]["optimizer"] is not None
    assert not [e for e in site["events"] if e[0] == "write"]
    notes = report["data"]["inverter_state_fallback"]
    assert any("не задан tou_soc_entity_template" in n for n in notes)
    assert _skipped(report)
    assert "в инвертор ничего не записано" in report["summary"]


def test_supervisor_options_single_with_extras_block_writes(site):
    _setup(site, "single")
    site["setup"](apply_mode=True)
    report = pipeline.run()
    assert report["advisory"]["programs"]
    assert not [e for e in site["events"] if e[0] == "write"]
    notes = report["data"]["inverter_state_fallback"]
    assert any("«Один инвертор» не допускает" in n for n in notes)
    assert _skipped(report)


def test_inverter_programs_never_raise_on_missing_templates(fake_site):  # noqa: F811
    _setup(fake_site, "independent", tou_soc_entity_template="", tou_time_entity_template="")
    ent = pipeline.resolve_entities(pipeline.options())
    programs, notes = pipeline.inverter_programs(ent)
    assert programs[1] == []
    assert notes == ["Инвертор 2: зоны недоступны (шаблоны зон не заданы или неверны)"]


def test_supervisor_options_with_malformed_extra_template_still_plan(site):
    _setup(site, "independent", tou_soc_entity_template="number.i2_{zone}_soc")
    site["setup"](apply_mode=True)
    report = pipeline.run()
    assert report["advisory"]["programs"]
    assert not [e for e in site["events"] if e[0] == "write"]
    assert "Инвертор 2: зоны недоступны (шаблоны зон не заданы или неверны)" in (
        report["data"]["inverter_state_fallback"]
    )
    assert _skipped(report)


def test_duplicate_names_keep_each_inverters_programs(fake_site):  # noqa: F811
    _setup(fake_site, "independent", name="Инвертор 1")
    fake_site["states"]["time.i2_program_3_time"] = "09:00:00"
    ent = pipeline.resolve_entities(pipeline.options())
    programs, notes = pipeline.inverter_programs(ent)
    assert list(programs) == [0, 1]
    assert programs[0][2]["from"].startswith("10:00")
    assert programs[1][2]["from"].startswith("09:00")
    assert notes == ["зона 3: 10:00 у Инвертор 1, 09:00 у Инвертор 1"]


def test_duplicate_names_write_targets_decided_per_inverter(fake_site):  # noqa: F811
    _setup(fake_site, "independent", name="Инвертор 1")
    ent = pipeline.resolve_entities(pipeline.options())
    programs, _ = pipeline.inverter_programs(ent)
    for p in programs[1]:
        p["soc_pct"] = 50.0  # the slave is on the plan, the master (30 %) is not
    items, deferred = pipeline.write_targets(ent, programs, {1: 50}, [], 5, pipeline.options())
    assert [i["entity"] for i in items] == [f"{MASTER}1_soc"]
    assert deferred == 0


def test_duplicate_names_block_writes_at_runtime(site):
    _setup(site, "independent", name="Инвертор 1")
    site["setup"](apply_mode=True)
    report = pipeline.run()
    assert not [e for e in site["events"] if e[0] == "write"]
    assert "Названия инверторов должны быть разными" in report["data"]["inverter_state_fallback"]
    assert _skipped(report)


def test_throttled_run_aligns_a_lagging_inverter(site):
    """A zone the inverters disagree on is written at once; agreeing zones wait."""
    _independent(site)
    pipeline.run()  # the full write
    first = pipeline._last_apply_utc()
    targets = _zone_values(_writes(site, MASTER), MASTER)
    assert targets
    lagging, target = max(targets.items(), key=lambda kv: kv[1])
    site["states"][f"{SLAVE}{lagging}_soc"] = str(target - 10)  # unconfirmed or set by hand
    agreeing = next(n for n in range(1, 7) if n != lagging and int(targets.get(n, 100)) <= 85)
    for prefix in (MASTER, SLAVE):
        site["states"][f"{prefix}{agreeing}_soc"] = str(int(targets.get(agreeing, 30)) + 10)
    site["events"].clear()
    report = pipeline.run()
    assert not _writes(site, MASTER), report["notification"]
    assert _writes(site, SLAVE) == {f"{SLAVE}{lagging}_soc": target}
    assert report["apply_deferred"]["count"] >= 2  # the agreeing zone on both inverters
    line = (
        f"зона {lagging}: у инверторов разные значения "
        f"(Инвертор 1: {target:g}%, Инвертор 2: {target - 10:g}%) — выравниваю"
    )
    assert f"• {line}" in report["summary"].splitlines()
    assert f"• {line}" in report["notification"].splitlines()
    assert line not in report["data"]["inverter_state_fallback"]
    assert not report["advisory"]["apply_errors"]
    assert pipeline._last_apply_utc() == first  # the throttle window is unchanged


def test_throttled_run_aligns_a_flag_set_by_hand(site):
    _independent_switches(site)
    pipeline.run()  # the full write
    assert site["states"]["switch.i2_program_3_charging"] == "off"
    site["states"]["switch.i2_program_3_charging"] = "on"
    site["events"].clear()
    report = pipeline.run()
    assert not _writes(site, "switch.inverter_"), report["notification"]
    assert _writes(site, "switch.i2_") == {"switch.i2_program_3_charging": "turn_off"}
    assert (
        "• зона 3: у инверторов разные значения (Инвертор 1: off, Инвертор 2: on) — выравниваю"
        in report["summary"].splitlines()
    )


def test_agreeing_inverters_stay_throttled(site):
    _independent(site)
    pipeline.run()
    for n in range(1, 7):
        site["states"][f"{MASTER}{n}_soc"] = "95"
        site["states"][f"{SLAVE}{n}_soc"] = "95"
    site["events"].clear()
    report = pipeline.run()
    assert not [e for e in site["events"] if e[0] == "write"], report["notification"]
    assert report["apply_deferred"]["count"] > 0
    assert "выравниваю" not in report["summary"]


def test_failed_alignment_waits_for_the_next_full_write(site):
    """An inverter that rejects the aligned write is not retried on every
    throttled run: only the next full write tries it again."""
    _independent(site)
    pipeline.run()  # the full write
    first = pipeline._last_apply_utc()
    targets = _zone_values(_writes(site, MASTER), MASTER)
    assert targets
    lagging, target = max(targets.items(), key=lambda kv: kv[1])
    entity = f"{SLAVE}{lagging}_soc"
    site["states"][entity] = str(target - 10)
    site["ignore"][entity] = 100  # the device never takes the value
    report = pipeline.run()
    assert report["advisory"]["apply_errors"] == [f"Инвертор 2: зона {lagging} (запись не подтверждена)"]
    site["events"].clear()
    report = pipeline.run()
    assert entity not in _writes(site, SLAVE), report["notification"]
    assert not report["advisory"]["apply_errors"]
    assert "выравниваю" not in report["summary"]
    # The next full write tries every zone again and forgets the failure.
    pipeline._save_last_apply(first - pipeline.timedelta(hours=13))
    site["events"].clear()
    pipeline.run()
    assert entity in _writes(site, SLAVE)
    assert not pipeline.data_store.exists(site["data"] / pipeline.ALIGNMENT_FAILURES)


def test_misaligned_zone_within_a_step_of_the_plan_is_only_raised(site):
    _independent(site)
    pipeline.run()  # the full write
    targets = {n: int(float(site["states"][f"{MASTER}{n}_soc"])) for n in range(1, 7)}
    n, target = min(targets.items(), key=lambda kv: kv[1])
    # Six points apart (more than one 5 % step), each within a step of the plan.
    site["states"][f"{MASTER}{n}_soc"] = str(target - 3)
    site["states"][f"{SLAVE}{n}_soc"] = str(target + 3)
    site["events"].clear()
    report = pipeline.run()
    # Below the plan is raised however little; above it by under a step stays.
    assert [e for e in site["events"] if e[0] == "write"] == [("write", f"{MASTER}{n}_soc", target)]
    assert "выравниваю" in report["summary"]
