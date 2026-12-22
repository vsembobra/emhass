"""Writing the plan into several inverters (one shared battery)."""

import sys
from pathlib import Path

import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import pipeline  # noqa: E402

from tests.fixture_clock import fixture_clock  # noqa: E402
from tests.test_addon_multi_state import _setup  # noqa: E402
from tests.test_addon_pipeline_run import (  # noqa: E402, F401
    DEYE_OPTIONS,
    _flag,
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


@fixture_clock()
def test_shared_battery_corrects_only_lagging_soc_even_with_ample_charge(site, monkeypatch):
    _independent(site, optimizer_enabled=False, reduce_inverter_writes=True, min_soc_pct=30, capacity_kwh=30)
    monkeypatch.setattr(pipeline, "WRITE_MARGIN", pipeline.timedelta(minutes=30))
    site["states"].update({"sensor.inverter_battery": "100", "sensor.i2_soc": "100", f"{SLAVE}4_soc": "10"})
    report = pipeline.run()
    assert not _writes(site, MASTER)
    assert _writes(site, SLAVE) == {f"{SLAVE}4_soc": 30}
    assert not report["advisory"].get("held_commands")
    site["events"].clear()
    pipeline.run()
    assert not _writes(site, MASTER) and not _writes(site, SLAVE)


def test_lagging_inverter_catches_up(site):
    _independent(site)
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


@fixture_clock()
def test_shared_battery_corrects_only_lagging_future_flag(site, monkeypatch):
    _independent_switches(site, optimizer_enabled=False, min_soc_pct=30, replan_minutes=60)
    pipeline.run()
    monkeypatch.setattr(pipeline, "WRITE_MARGIN", pipeline.timedelta(minutes=30))
    site["states"]["switch.i2_program_3_charging"] = "on"
    report = pipeline.run()
    assert not report["advisory"].get("held_commands")
    assert len(report["advisory"]["applied"]) == 1
    assert site["states"]["switch.i2_program_3_charging"] == "off"


def test_lagging_flag_catches_up(site):
    _independent_switches(site)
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


def test_shared_battery_corrects_both_sides_of_plan_even_within_one_step(site):
    _independent(site)
    pipeline.run()
    targets = {n: int(float(site["states"][f"{MASTER}{n}_soc"])) for n in range(1, 7)}
    n, target = min(targets.items(), key=lambda kv: kv[1])
    # Six points apart (more than one 5 % step), each within a step of the plan.
    site["states"][f"{MASTER}{n}_soc"] = str(target - 3)
    site["states"][f"{SLAVE}{n}_soc"] = str(target + 3)
    site["events"].clear()
    report = pipeline.run()
    assert not report["advisory"]["apply_errors"]
    assert _writes(site, MASTER) == {f"{MASTER}{n}_soc": target}
    assert _writes(site, SLAVE) == {f"{SLAVE}{n}_soc": target}


def test_the_emptiest_battery_decides_whether_there_is_plenty_of_charge(site):
    _setup(site, "independent", capacity_kwh=30)
    ent = pipeline.resolve_entities(pipeline.options())
    assert pipeline.weakest_battery(ent, 55.0, 40.0) == (55.0, 40.0)  # one shared battery
    site["setup"](apply_mode=True, battery_layout="separate", capacity_kwh=10)
    site["states"]["sensor.i2_soc"] = "20"
    ent = pipeline.resolve_entities(pipeline.options())
    # Either battery may have to carry the house: the lowest charge, the smallest size.
    assert pipeline.weakest_battery(ent, 30.0, 32.0) == (20.0, 8.0)  # 40 kWh nominal at 80 % health
    site["states"]["sensor.i2_soc"] = "unavailable"
    assert pipeline.weakest_battery(ent, 30.0, 32.0) == (None, 8.0)


def test_separate_batteries_one_plan_and_no_partial_soc_writes(site):
    _setup(site, "independent", capacity_kwh=30)
    site["setup"](apply_mode=True, battery_layout="separate", capacity_kwh=10)
    site["states"]["sensor.i2_soc"] = "20"
    report = pipeline.run()
    assert float(report["battery_now_pct"]) == 30
    assert report["data"]["capacity_kwh"] == 40
    master = _zone_values(_writes(site, MASTER), MASTER)
    assert master and master == _zone_values(_writes(site, SLAVE), SLAVE)
    site["events"].clear()
    site["states"]["sensor.i2_soc"] = "unavailable"
    with pytest.raises(RuntimeError, match="SOC"):
        pipeline.run()
    assert not [e for e in site["events"] if e[0] == "write"]


def _shared_zone(site, first, second, flags=False):
    if flags:
        _independent_switches(site)
    else:
        _independent(site)
    opts = pipeline.options()
    ent = pipeline.resolve_entities(opts)
    site["states"][f"{MASTER}1_soc"] = str(first)
    site["states"][f"{SLAVE}1_soc"] = str(second)
    programs, notes = pipeline.inverter_programs(ent)
    assert not notes
    return ent, programs, opts


def test_one_inverters_journal_cannot_split_identical_zones(site):
    ent, programs, opts = _shared_zone(site, 20, 20)
    first = f"{MASTER}1_soc"
    rules = pipeline.WriteRules(due={1}, period={1: "period"}, written={first: ("period", 20)})
    items, _ = pipeline.write_targets(ent, programs, {1: 25}, [], 5, opts, rules=rules)
    assert {i["entity"]: i["expected"] for i in items} == {first: 25, f"{SLAVE}1_soc": 25}


def test_shared_sync_respects_stand_in_events_retry_limits_and_separate_banks(site):
    ent, programs, opts = _shared_zone(site, 30, 35)
    target = {1: 30}
    for rules, stand_in in [(pipeline.WriteRules(scheduled=False), False), (pipeline.WriteRules(), True)]:
        items, _ = pipeline.write_targets(ent, programs, target, [], 5, opts, rules=rules, raise_only=stand_in)
        assert not items
    rules = pipeline.WriteRules(failures={f"{SLAVE}1_soc|30.0": pipeline.RETRY_LIMIT})
    items, _ = pipeline.write_targets(ent, programs, target, [], 5, opts, rules=rules)
    assert len(items) == 1 and "error" in items[0]
    ent["banks"] = {"sensor.inverter_battery": 20, "sensor.i2_soc": 30}
    items, _ = pipeline.write_targets(ent, programs, target, [], 5, opts, rules=pipeline.WriteRules())
    assert not items


def test_shared_charge_switch_aligns_soc_already_enabled_elsewhere(site):
    ent, programs, opts = _shared_zone(site, 43, 43, flags=True)
    programs[1][0]["grid_charge"] = "off"
    items, _ = pipeline.write_targets(ent, programs, {1: 40}, [_flag("on")], 5, opts, rules=pipeline.WriteRules())
    assert {i["entity"] for i in items} == {f"{MASTER}1_soc", f"{SLAVE}1_soc", "switch.i2_program_1_charging"}
    site["ignore"][f"{MASTER}1_soc"] = 2
    confirmed, errors = pipeline.execute_writes(items, 5, retry=True)
    assert errors and [i["entity"] for i in confirmed] == [f"{SLAVE}1_soc"]
    assert not _writes(site, "switch.")


def test_equal_shared_zones_keep_write_savings(site):
    ent, programs, opts = _shared_zone(site, 20, 20)
    rules = pipeline.WriteRules(due={1}, reduce_writes=True, ample_pct=65)
    held = []
    items, _ = pipeline.write_targets(ent, programs, {1: 30}, [], 5, opts, rules=rules, held_commands=held)
    assert not items
    assert [h["kind"] for h in held] == ["ample", "ample"]


def test_shared_zone_with_exhausted_peer_does_not_create_new_split(site):
    ent, programs, opts = _shared_zone(site, 50, 50)
    rules = pipeline.WriteRules(due={1}, failures={f"{SLAVE}1_soc|30.0": pipeline.RETRY_LIMIT})
    items, _ = pipeline.write_targets(ent, programs, {1: 30}, [], 5, opts, rules=rules)
    assert len(items) == 1 and "error" in items[0]


def test_shared_flag_bad_select_cannot_switch_other_inverter_alone(site):
    ent, programs, opts = _shared_zone(site, 40, 40, flags=True)
    ent["inverters"][1]["tou_grid_charge"][0] = "select.bad"
    programs[1][0].update(grid_charge="Disabled", grid_charge_options=["Disabled"])
    items, _ = pipeline.write_targets(ent, programs, {1: 40}, [_flag("off")], 5, opts)
    assert len(items) == 1 and "error" in items[0]


def test_shared_battery_three_peers_only_correct_nonmatching_values(site):
    ent, programs, opts = _shared_zone(site, 30, 35, flags=True)
    third = dict(ent["inverters"][1], name="Third", tou_soc=["number.third"], tou_grid_charge=["switch.third"])
    ent["inverters"].append(third)
    programs[2] = [dict(programs[1][0], soc_pct=30, grid_charge="off")]
    flag = dict(_flag("on"), for_reserve=False)
    items, _ = pipeline.write_targets(ent, programs, {1: 30}, [flag], 5, opts, rules=pipeline.WriteRules())
    assert {i["entity"]: i["expected"] for i in items} == {f"{SLAVE}1_soc": 30, "switch.third": "on"}


def test_shared_reserve_activation_does_not_split_an_equal_zone_on_event(site):
    ent, programs, opts = _shared_zone(site, 43, 43, flags=True)
    programs[1][0]["grid_charge"] = "off"
    rules = pipeline.WriteRules(scheduled=False, reserve={1: 40})
    items, _ = pipeline.write_targets(ent, programs, {1: 40}, [_flag("on")], 5, opts, rules=rules)
    assert {i["entity"] for i in items} == {f"{MASTER}1_soc", f"{SLAVE}1_soc", "switch.i2_program_1_charging"}


def test_fallback_cannot_split_shared_soc_when_only_one_flag_needs_enabling(site):
    ent, programs, opts = _shared_zone(site, 50, 50, flags=True)
    programs[1][0]["grid_charge"] = "off"
    items, _ = pipeline.write_targets(
        ent, programs, {1: 40}, [_flag("on")], 5, opts, rules=pipeline.WriteRules(), raise_only=True
    )
    assert not [i for i in items if "service" in i]
