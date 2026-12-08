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
    assert batt and batt[0]["status"] == "missing" and batt[0]["key"] is None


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
