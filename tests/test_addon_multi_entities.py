"""Entity resolution for several inverters sharing one battery."""

import sys
from pathlib import Path

import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import pipeline  # noqa: E402

from tests.test_addon_pipeline_run import default_options  # noqa: E402

EXTRA = {
    "name": "Инвертор 2",
    "entity_load_power": "sensor.i2_load",
    "entity_critical_load_power": "",
    "entity_pv_power": "sensor.i2_pv",
    "entity_battery_power": "sensor.i2_batt",
    "entity_grid_power": "0",
    "entity_export_counter": "sensor.i2_export",
    "entity_battery_soc": "sensor.i2_soc",
    "tou_soc_entity_template": "number.i2_program_{n}_soc",
    "tou_time_entity_template": "time.i2_program_{n}_time",
    "tou_grid_charge_entity_template": "",
}


def multi_options(**extra_overrides) -> dict:
    opts = default_options()
    opts["inverter_topology"] = "parallel"
    opts["extra_inverters"] = [{**EXTRA, **extra_overrides}]
    return opts


def test_single_ent_unchanged():
    opts = default_options()
    ent = pipeline.resolve_entities(opts)
    assert ent["mean_sensors"]["load_kw"] == ("sensor.inverter_load_power", 0.001)
    assert ent["soc"] == "sensor.inverter_battery"
    assert ent["export_counter"] == "sensor.inverter_total_energy_export"
    assert len(ent["inverters"]) == 1
    assert ent["inverters"][0]["tou_soc"] == ent["tou_soc"]
    assert ent["inverters"][0]["tou_time"] == ent["tou_time"]
    assert ent["inverters"][0]["tou_grid_charge"] == ent["tou_grid_charge"]
    assert ent["sum_sensors"]["load_kw"] == [("sensor.inverter_load_power", 0.001)]
    assert "temp_air_observed_c" not in ent["sum_sensors"]
    assert ent["export_counters"] == ["sensor.inverter_total_energy_export"]
    assert pipeline.inverter_set_fingerprint(ent) is None


def test_sum_sensors_master_first_and_empty_extras_omitted():
    ent = pipeline.resolve_entities(multi_options())
    assert ent["topology"] == "parallel"
    assert ent["sum_sensors"]["load_kw"] == [
        ("sensor.inverter_load_power", 0.001),
        ("sensor.i2_load", 0.001),
    ]
    assert len(ent["sum_sensors"]["critical_load_kw"]) == 1
    assert ent["sum_sensors"]["grid_power_kw_raw_sign"][1] == ("0", 0.001)
    assert ent["export_counters"] == ["sensor.inverter_total_energy_export", "sensor.i2_export"]
    assert ent["inverters"][1]["name"] == "Инвертор 2"
    assert ent["inverters"][1]["tou_soc"][0] == "number.i2_program_1_soc"
    assert len(ent["inverters"][1]["tou_soc"]) == 6
    assert ent["inverters"][1]["tou_grid_charge"] == []
    assert ent["mean_sensors"]["load_kw"] == ("sensor.inverter_load_power", 0.001)


def test_fingerprint_changes_when_extra_sensor_changes():
    a = pipeline.inverter_set_fingerprint(pipeline.resolve_entities(multi_options()))
    b = pipeline.inverter_set_fingerprint(
        pipeline.resolve_entities(multi_options(entity_pv_power="sensor.other"))
    )
    assert a and b and a != b and len(a) == 12


def test_sum_parts_none_if_any_missing():
    assert pipeline.sum_parts([1.0, None]) is None
    assert pipeline.sum_parts([]) is None
    assert pipeline.sum_parts([1.0, 2.0]) == 3.0


def test_validate_entities_lists_extra_inverter_rows(monkeypatch):
    opts = multi_options()
    monkeypatch.setattr(pipeline, "options", lambda: opts)
    monkeypatch.setattr(pipeline, "option_sources", lambda: {})
    states = [
        {"entity_id": "sensor.i2_load", "state": "100"},
        {"entity_id": "sensor.i2_pv", "state": "5"},
    ]
    monkeypatch.setattr(pipeline, "ha_get", lambda path, timeout=10: states)
    monkeypatch.setattr(pipeline, "_STATES", None)
    rows = {r["label"]: r for r in pipeline.validate_entities()}
    pv = [r for label, r in rows.items() if label.startswith("Инвертор 2: ") and r["entity"] == "sensor.i2_pv"]
    assert pv and pv[0]["status"] == "ok"
    batt = [r for label, r in rows.items() if label.startswith("Инвертор 2: ") and r["entity"] == "sensor.i2_batt"]
    assert batt and batt[0]["status"] == "missing"
    assert batt[0]["key"] == "extra_inverters.0.entity_battery_power"


def test_entities_are_grouped_by_inverter(monkeypatch):
    """Two inverters: each one's sensors sit under its own heading, the
    second one's are editable in place and its empty sensors are listed too."""
    opts = multi_options()
    monkeypatch.setattr(pipeline, "options", lambda: opts)
    monkeypatch.setattr(pipeline, "option_sources", lambda: {})
    monkeypatch.setattr(pipeline, "ha_get", lambda path, timeout=10: [])
    monkeypatch.setattr(pipeline, "_STATES", None)
    rows = pipeline.validate_entities()
    by_key = {r["key"]: r for r in rows if r["key"]}
    master, extra = by_key["entity_pv_power"], by_key["extra_inverters.0.entity_pv_power"]
    assert (master["group"], extra["group"]) == ("Инвертор 1", "Инвертор 2")
    assert master["group_order"] < extra["group_order"] < 0
    assert extra["short"] == "Мощность солнца" and extra["hint"] == master["hint"]
    assert by_key["extra_inverters.0.entity_critical_load_power"]["status"] == "skipped"
    # Site-wide sensors stay in their own groups, after the inverters.
    assert by_key["entity_grid_status"]["group"] == "Электросеть"
    assert by_key["entity_grid_status"]["group_order"] >= 0
    zones = [r for r in rows if r["label"] == "Зона 1: SOC"]
    assert zones and zones[0]["group"] == "Инвертор 1"


def test_single_inverter_keeps_the_usual_groups(monkeypatch):
    opts = default_options()
    monkeypatch.setattr(pipeline, "options", lambda: opts)
    monkeypatch.setattr(pipeline, "option_sources", lambda: {})
    monkeypatch.setattr(pipeline, "ha_get", lambda path, timeout=10: [])
    monkeypatch.setattr(pipeline, "_STATES", None)
    rows = pipeline.validate_entities()
    assert all("short" not in r and r["group_order"] >= 0 for r in rows)


def test_an_edit_of_one_extra_sensor_is_folded_into_the_list(monkeypatch):
    opts = multi_options()
    monkeypatch.setattr(pipeline, "options", lambda: opts)
    key = "extra_inverters.0.entity_pv_power"
    filtered, _, rejected, errors = pipeline._check_changes({key: " sensor.i2_pv_new "}, "ru")
    assert not errors and not rejected
    assert filtered["extra_inverters"][0]["entity_pv_power"] == "sensor.i2_pv_new"
    assert filtered["extra_inverters"][0]["entity_load_power"] == "sensor.i2_load"  # the rest is kept
    assert opts["extra_inverters"][0]["entity_pv_power"] == "sensor.i2_pv"  # stored list untouched
    # A bad value is reported on the edited field, an unknown inverter is rejected.
    assert key in pipeline._check_changes({key: "not an entity"}, "ru")[3]
    assert pipeline._check_changes({"extra_inverters.5.entity_pv_power": "sensor.x"}, "ru")[2] == [
        "extra_inverters.5.entity_pv_power"
    ]
    assert pipeline._check_changes({"extra_inverters.0.color": "x"}, "ru")[2] == ["extra_inverters.0.color"]


def _legacy_audit(ent) -> list[str]:
    """The 0.21.1 implementation, verbatim."""
    return [
        e
        for e in (
            [e for e, _ in ent["mean_sensors"].values()]
            + list(ent["voltages"].values())
            + [ent["soc"], ent["export_counter"], ent["grid_binary"]]
        )
        if str(e or "").strip() and pipeline._plain_number(e) is None
    ]


def test_audit_entities_single_identical_to_legacy_with_duplicates():
    opts = default_options()
    opts["entity_critical_load_power"] = opts["entity_load_power"]  # shared on purpose
    ent = pipeline.resolve_entities(opts)
    result = pipeline._audit_entities(ent)
    assert result == _legacy_audit(ent)
    assert result.count("sensor.inverter_load_power") == 2


def test_audit_entities_multi_adds_extras_once_and_skips_constants():
    ent = pipeline.resolve_entities(multi_options())
    result = pipeline._audit_entities(ent)
    assert result[: len(_legacy_audit(ent))] == _legacy_audit(ent)
    for entity in ("sensor.i2_load", "sensor.i2_pv", "sensor.i2_batt", "sensor.i2_export"):
        assert result.count(entity) == 1
    assert "0" not in result
    assert result.count("sensor.inverter_pv_power") == 1


def test_fingerprint_ignores_the_order_of_extra_inverters():
    third = {
        **EXTRA, "name": "Инвертор 3", "entity_load_power": "sensor.i3_load",
        "entity_pv_power": "sensor.i3_pv", "entity_battery_power": "sensor.i3_batt",
        "entity_export_counter": "sensor.i3_export", "entity_battery_soc": "sensor.i3_soc",
        "tou_soc_entity_template": "number.i3_program_{n}_soc",
        "tou_time_entity_template": "time.i3_program_{n}_time",
    }
    opts = multi_options()
    forward = {**opts, "extra_inverters": [opts["extra_inverters"][0], third]}
    backward = {**opts, "extra_inverters": [third, opts["extra_inverters"][0]]}
    a = pipeline.inverter_set_fingerprint(pipeline.resolve_entities(forward))
    b = pipeline.inverter_set_fingerprint(pipeline.resolve_entities(backward))
    assert a is not None and a == b
    changed = {**backward, "extra_inverters": [{**third, "entity_pv_power": "sensor.i3_pv2"}, backward["extra_inverters"][1]]}
    assert pipeline.inverter_set_fingerprint(pipeline.resolve_entities(changed)) != a


@pytest.mark.parametrize("word", ["none", "None", " NONE "])
def test_none_in_extra_templates_means_not_set(word):
    ent = pipeline.resolve_entities(
        multi_options(
            tou_soc_entity_template=word,
            tou_time_entity_template=word,
            tou_grid_charge_entity_template=word,
        )
    )
    extra = ent["inverters"][1]
    assert extra["tou_soc"] == [] and extra["tou_time"] == [] and extra["tou_grid_charge"] == []
    # Zones set, flag "none": the zones stay, no flag entity named "none".
    ent = pipeline.resolve_entities(multi_options(tou_grid_charge_entity_template=word))
    assert len(ent["inverters"][1]["tou_soc"]) == 6
    assert ent["inverters"][1]["tou_grid_charge"] == []


def test_an_inverter_is_added_renamed_and_removed_from_its_block(monkeypatch):
    opts = default_options()
    opts["extra_pv_arrays"] = [{"name": "Поле 2", "kwp": 3.0, "tilt_deg": 30.0, "azimuth_deg": 90.0}]
    monkeypatch.setattr(pipeline, "options", lambda: opts)
    # Added: the index right after the last one; a single site becomes parallel.
    filtered, _, rejected, errors = pipeline._check_changes(
        {"extra_inverters.0.name": "Гараж", "extra_inverters.0.entity_pv_power": "sensor.g_pv"}, "ru"
    )
    assert not errors and not rejected
    assert filtered["extra_inverters"][0]["name"] == "Гараж"
    assert filtered["extra_inverters"][0]["entity_pv_power"] == "sensor.g_pv"
    assert filtered["inverter_topology"] == "parallel"
    # Renamed: an array bound to it follows the new name.
    opts.update(extra_inverters=filtered["extra_inverters"], inverter_topology="parallel", panel_inverter="Гараж")
    opts["extra_pv_arrays"][0]["inverter"] = "Гараж"
    filtered = pipeline._check_changes({"extra_inverters.0.name": "Сарай"}, "ru")[0]
    assert filtered["extra_pv_arrays"][0]["inverter"] == "Сарай" and filtered["panel_inverter"] == "Сарай"
    # Removed: its arrays fall back to the main inverter, the site is single again.
    filtered, _, rejected, errors = pipeline._check_changes({"extra_inverters.0": None}, "ru")
    assert not errors and not rejected and filtered["extra_inverters"] == []
    assert filtered["inverter_topology"] == "single"
    assert "inverter" not in filtered["extra_pv_arrays"][0] and filtered["panel_inverter"] == ""


def test_an_array_cannot_name_an_inverter_that_does_not_exist():
    opts = multi_options()
    opts["extra_pv_arrays"] = [{"name": "Поле 2", "kwp": 3.0, "tilt_deg": 30.0, "azimuth_deg": 90.0, "inverter": "Инвертор 2"}]
    pipeline.settings_lists.check_topology(opts)
    opts["extra_pv_arrays"][0]["inverter"] = "Инвертор 9"
    with pytest.raises(ValueError, match="Инвертор 9"):
        pipeline.settings_lists.check_topology(opts)
    opts["extra_pv_arrays"] = []
    opts["panel_inverter"] = "Инвертор 9"
    with pytest.raises(ValueError, match="Поле 1"):
        pipeline.settings_lists.check_topology(opts)


def test_each_inverter_block_lists_its_arrays_name_and_templates(monkeypatch):
    opts = multi_options()
    opts["extra_pv_arrays"] = [{"name": "Поле 2", "kwp": 3.0, "tilt_deg": 30.0, "azimuth_deg": 90.0, "inverter": "Инвертор 2"}]
    monkeypatch.setattr(pipeline, "options", lambda: opts)
    monkeypatch.setattr(pipeline, "option_sources", lambda: {})
    monkeypatch.setattr(pipeline, "ha_get", lambda path, timeout=10: [])
    monkeypatch.setattr(pipeline, "_STATES", None)
    rows = {r["label"]: r for r in pipeline.validate_entities()}
    assert rows["Инвертор 1: Панели"]["entity"].startswith("Поле 1:")
    assert rows["Инвертор 2: Панели"]["entity"].startswith("Поле 2: 3 кВтп")
    assert rows["Инвертор 2: Название"]["key"] == "extra_inverters.0.name"
    template = rows["Инвертор 2: Шаблон SOC зон"]
    assert template["key"] == "extra_inverters.0.tou_soc_entity_template"
    assert template["entity"] == "number.i2_program_{n}_soc" and template["hint"] and template["plain"]
    assert all(r["status"] != "missing" for r in (template, rows["Инвертор 2: Название"]))


def test_array_validation_checks_unsaved_inverter_and_owner(monkeypatch):
    opts = default_options()
    monkeypatch.setattr(pipeline, "options", lambda: opts)
    west = {"name": "West", "kwp": 3, "tilt_deg": 25, "azimuth_deg": 270, "inverter": "Garage"}
    changes = {"extra_pv_arrays": [west]}
    assert "extra_pv_arrays" in pipeline.validate_options(changes)
    changes.update({"extra_inverters.0.name": "Garage", "extra_inverters.0.entity_pv_power": "sensor.g_pv"})
    assert pipeline.validate_options(changes) == {}
    changes["extra_pv_arrays"] = [west, dict(west, inverter="")]
    assert "extra_pv_arrays" in pipeline.validate_options(changes)
    assert "panel_inverter" in pipeline.validate_options({"panel_inverter": "Missing"})


def test_save_new_inverter_with_arrays_and_rename(monkeypatch):
    opts = default_options()
    posted = []
    monkeypatch.setattr(pipeline, "options", lambda: opts)
    monkeypatch.setattr(pipeline, "supervisor_options", lambda: opts)
    monkeypatch.setattr(pipeline, "_post_options", posted.append)
    monkeypatch.setattr(pipeline, "_write_options", opts.update)
    changes = {
        "inverter_topology": "parallel",
        "extra_inverters.0.name": "Garage",
        "panel_kwp": "5,4",
        "panel_inverter": "Garage",
        "extra_pv_arrays": [{"name": "East", "kwp": 3.6, "tilt_deg": 14.5, "azimuth_deg": 90, "inverter": "Garage"}],
    }
    errors = pipeline.validate_options(changes)
    assert "extra_inverters.0.name" in errors
    with pytest.raises(pipeline.OptionErrors) as exc:
        pipeline.update_options(changes)
    assert exc.value.errors == errors and not posted
    changes["extra_inverters.0.entity_pv_power"] = "sensor.g_pv"
    assert pipeline.validate_options(changes) == {}
    pipeline.update_options(changes)
    assert posted[-1]["extra_pv_arrays"] == changes["extra_pv_arrays"]
    assert opts["panel_kwp"] == 5.4
    pipeline.update_options({"extra_inverters.0.name": "Roof"})
    assert posted[-1]["panel_inverter"] == opts["extra_pv_arrays"][0]["inverter"] == "Roof"


def test_switch_to_separate_batteries_requires_unique_sensors_and_capacity(monkeypatch):
    opts = multi_options()
    monkeypatch.setattr(pipeline, "options", lambda: opts)
    changes = {"battery_layout": "separate"}
    assert pipeline.validate_options(changes)
    changes["extra_inverters.0.capacity_kwh"] = "12,5"
    assert not pipeline.validate_options(changes)
    changes["extra_inverters.0.entity_battery_soc"] = opts["entity_battery_soc"]
    assert pipeline.validate_options(changes)
    changes["extra_inverters.0.entity_battery_soc"] = ""
    assert pipeline.validate_options(changes)
    opts.update(battery_layout="separate")
    opts["extra_inverters"][0]["capacity_kwh"] = 12.5
    assert pipeline._check_changes({"extra_inverters.0": None}, "ru")[0]["battery_layout"] == "shared"


def test_save_separate_batteries_and_new_array_together(monkeypatch):
    opts = default_options()
    posted = []
    monkeypatch.setattr(pipeline, "options", lambda: opts)
    monkeypatch.setattr(pipeline, "supervisor_options", lambda: opts)
    monkeypatch.setattr(pipeline, "_post_options", posted.append)
    monkeypatch.setattr(pipeline, "_write_options", opts.update)
    changes = {
        "inverter_topology": "parallel",
        "battery_layout": "separate",
        "capacity_kwh": "10",
        "extra_inverters.0.capacity_kwh": "12,5",
        "extra_inverters.0.name": "Garage",
        "extra_inverters.0.entity_battery_soc": "sensor.g_soc",
        "extra_pv_arrays": [{"name": "East", "kwp": 3, "tilt_deg": 15, "azimuth_deg": 90, "inverter": "Garage"}],
    }
    assert pipeline.validate_options(changes) == {}
    pipeline.update_options(changes)
    assert posted[-1]["extra_inverters"][0]["capacity_kwh"] == 12.5
    assert posted[-1]["extra_pv_arrays"] == changes["extra_pv_arrays"]
    assert sum(pipeline.resolve_entities(opts)["banks"].values()) == 22.5
    pipeline.update_options({"extra_inverters.0": None})
    assert opts["battery_layout"] == "shared" and opts["capacity_kwh"] == 10
    assert not pipeline.resolve_entities(opts)["banks"]


def test_nested_save_preserves_fresher_supervisor_capacity_and_bindings(monkeypatch):
    local = multi_options(capacity_kwh=10)
    current = multi_options(capacity_kwh=20)
    current["panel_inverter"] = EXTRA["name"]
    current["extra_pv_arrays"] = [
        {"name": "West", "kwp": 4, "tilt_deg": 20, "azimuth_deg": 270, "inverter": EXTRA["name"]}
    ]
    posted = []
    monkeypatch.setattr(pipeline, "options", lambda: local)
    monkeypatch.setattr(pipeline, "supervisor_options", lambda: current)
    monkeypatch.setattr(pipeline, "_post_options", posted.append)
    monkeypatch.setattr(pipeline, "_write_options", local.update)
    pipeline.update_options({"extra_inverters.0.name": "Garage"})
    assert posted[0]["extra_inverters"][0]["capacity_kwh"] == 20
    assert posted[0]["panel_inverter"] == posted[0]["extra_pv_arrays"][0]["inverter"] == "Garage"


def test_unknown_field_cannot_create_phantom_inverter(monkeypatch):
    monkeypatch.setattr(pipeline, "options", multi_options)
    changes = {"extra_inverters.0.name": "Garage", "extra_inverters.1.typo": 100}
    filtered, _, rejected, _ = pipeline._check_changes(changes, "ru")
    assert rejected == ["extra_inverters.1.typo"]
    assert len(filtered["extra_inverters"]) == 1


def test_stale_index_cannot_overwrite_another_inverter(monkeypatch):
    monkeypatch.setattr(pipeline, "options", multi_options)
    monkeypatch.setattr(pipeline, "supervisor_options", lambda: multi_options(name="Replacement"))
    monkeypatch.setattr(pipeline, "_post_options", lambda opts: pytest.fail("unexpected write"))
    with pytest.raises(pipeline.OptionErrors, match="обновите"):
        pipeline.update_options({"extra_inverters.0.capacity_kwh": 20})


def test_rename_main_array_with_existing_extra(monkeypatch):
    opts = default_options()
    opts["extra_pv_arrays"] = [{"name": "Запад", "kwp": 3, "tilt_deg": 25, "azimuth_deg": 270}]
    posted = []
    monkeypatch.setattr(pipeline, "options", lambda: opts)
    monkeypatch.setattr(pipeline, "supervisor_options", lambda: opts)
    monkeypatch.setattr(pipeline, "_post_options", posted.append)
    monkeypatch.setattr(pipeline, "_write_options", opts.update)
    for invalid in ("  ", "Запад"):
        assert "panel_name" in pipeline.validate_options({"panel_name": invalid})
    before = pipeline.pv_arrays_report(opts)
    pipeline.update_options({"panel_name": "  Юг  "})
    assert posted[-1]["panel_name"] == "Юг"
    assert pipeline.pv_arrays_report(opts) == [dict(before[0], name="Юг"), before[1]]
