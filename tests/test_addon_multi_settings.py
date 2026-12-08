"""Settings for extra inverters, extra PV arrays and the inverter topology."""

import json
import sys
from pathlib import Path

import pytest
import yaml

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import options_meta  # noqa: E402
import pipeline  # noqa: E402
import settings_lists  # noqa: E402

from tests.test_addon_multi_state import _setup  # noqa: E402
from tests.test_addon_pipeline_run import fake_site  # noqa: E402, F401

TEMPLATES = {
    "tou_soc_entity_template": "number.inv_program_{n}_soc",
    "tou_time_entity_template": "select.inv_program_{n}_time",
}
B_TEMPLATES = {
    "tou_soc_entity_template": "number.b_program_{n}_soc",
    "tou_time_entity_template": "select.b_program_{n}_time",
}
B_POWER = {"entity_pv_power": "sensor.b_pv"}  # an extra inverter needs a power sensor


def test_defaults_are_single_and_empty():
    assert options_meta.DEFAULTS["inverter_topology"] == "single"
    assert options_meta.DEFAULTS["extra_inverters"] == []
    assert options_meta.DEFAULTS["extra_pv_arrays"] == []


def test_extra_inverter_rejects_unknown_key_and_bad_entity():
    with pytest.raises(ValueError):
        settings_lists.extra_inverters([{"name": "B", "colour": "red"}])
    with pytest.raises(ValueError):
        settings_lists.extra_inverters([{"name": "B", "entity_pv_power": "not an entity"}])
    with pytest.raises(ValueError):
        settings_lists.extra_inverters([{"name": "B", "tou_soc_entity_template": "number.x_soc"}])


def test_extra_inverter_defaults_and_normalises():
    rows = settings_lists.extra_inverters(
        [{"name": " B ", "entity_pv_power": "sensor.b_pv", "entity_load_power": "5"}]
    )
    assert rows[0]["name"] == "B"
    assert rows[0]["entity_pv_power"] == "sensor.b_pv"
    assert rows[0]["entity_load_power"] == "5"
    assert rows[0]["entity_grid_power"] == ""
    assert rows[0]["tou_soc_entity_template"] == ""


def test_extra_pv_array_ranges():
    with pytest.raises(ValueError):
        settings_lists.extra_pv_arrays([{"name": "W", "kwp": 0, "tilt_deg": 30, "azimuth_deg": 270}])
    with pytest.raises(ValueError):
        settings_lists.extra_pv_arrays([{"name": "W", "kwp": 4, "tilt_deg": 30, "azimuth_deg": 361}])
    rows = settings_lists.extra_pv_arrays(
        [{"name": "West", "kwp": 4, "tilt_deg": 30, "azimuth_deg": 270}]
    )
    assert rows == [{"name": "West", "kwp": 4.0, "tilt_deg": 30.0, "azimuth_deg": 270.0}]
    assert all(isinstance(rows[0][k], float) for k in ("kwp", "tilt_deg", "azimuth_deg"))


def test_coerce_option_dispatches_new_types():
    assert options_meta.coerce_option("extra_inverters", []) == []
    assert options_meta.coerce_option("extra_pv_arrays", []) == []
    assert options_meta.coerce_option("inverter_topology", "parallel") == "parallel"
    with pytest.raises(ValueError):
        options_meta.coerce_option("inverter_topology", "triple")


def test_single_with_extra_inverters_rejected():
    opts = {"inverter_topology": "single", "extra_inverters": [{"name": "B"}]}
    with pytest.raises(ValueError):
        settings_lists.check_topology(opts)


def test_parallel_without_extras_rejected():
    for topology in ("parallel", "independent"):
        with pytest.raises(ValueError):
            settings_lists.check_topology({"inverter_topology": topology, "extra_inverters": []})


def test_independent_requires_equal_zone_templates():
    extra = {"name": "B", **B_TEMPLATES, **B_POWER}
    ok = {"inverter_topology": "independent", "extra_inverters": [extra], **TEMPLATES}
    settings_lists.check_topology(ok)
    bad = {**ok, "extra_inverters": [{"name": "B", "tou_time_entity_template": "select.b_{n}", **B_POWER}]}
    with pytest.raises(ValueError):
        settings_lists.check_topology(bad)
    no_master = {"inverter_topology": "independent", "extra_inverters": [extra]}
    with pytest.raises(ValueError):
        settings_lists.check_topology(no_master)


def test_duplicate_entity_across_inverters_rejected():
    opts = {
        "inverter_topology": "parallel",
        "entity_pv_power": "sensor.pv",
        "extra_inverters": [{"name": "B", "entity_pv_power": "sensor.pv"}],
    }
    with pytest.raises(ValueError):
        settings_lists.check_topology(opts)
    opts["extra_inverters"][0]["entity_pv_power"] = "sensor.pv_b"
    settings_lists.check_topology(opts)


def test_duplicate_names_rejected():
    base = {"inverter_topology": "parallel"}
    with pytest.raises(ValueError):
        settings_lists.check_topology({**base, "extra_inverters": [{"name": "Инвертор 1"}]})
    with pytest.raises(ValueError):
        settings_lists.check_topology({**base, "extra_inverters": [{"name": "B"}, {"name": "B"}]})
    arrays = [{"name": "W", "kwp": 1, "tilt_deg": 1, "azimuth_deg": 1}] * 2
    with pytest.raises(ValueError):
        settings_lists.check_topology(
            {**base, "extra_inverters": [{"name": "B"}], "extra_pv_arrays": arrays}
        )


def test_error_language_follows_lang():
    with pytest.raises(ValueError, match="inverter"):
        settings_lists.check_topology({"inverter_topology": "parallel"}, lang="en")


def test_update_options_runs_topology_check(monkeypatch, tmp_path):
    (tmp_path / "options.json").write_text(json.dumps({"inverter_topology": "single"}))
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    monkeypatch.setattr(pipeline, "supervisor_options", lambda: None)
    with pytest.raises(ValueError):
        pipeline.update_options({"inverter_topology": "parallel"})


def test_config_yaml_schema_lists_new_keys():
    config = yaml.safe_load((ADDON / "config.yaml").read_text())
    assert isinstance(config["schema"]["extra_inverters"], list)
    assert isinstance(config["schema"]["extra_inverters"][0], dict)
    assert isinstance(config["schema"]["extra_pv_arrays"], list)
    assert isinstance(config["schema"]["extra_pv_arrays"][0], dict)
    assert config["options"]["inverter_topology"] == "single"
    assert config["options"]["extra_inverters"] == []
    for lang in config["translations"].values():
        for key in ("inverter_topology", "extra_inverters", "extra_pv_arrays"):
            assert lang["configuration"][key]["name"]


def test_extra_array_cannot_reuse_master_array_name():
    opts = {
        "inverter_topology": "single",
        "extra_pv_arrays": [{"name": "Поле 1", "kwp": 1, "tilt_deg": 1, "azimuth_deg": 1}],
    }
    with pytest.raises(ValueError):
        settings_lists.check_topology(opts)


def test_independent_needs_flag_templates_on_all_inverters_or_none():
    flag = "tou_grid_charge_entity_template"
    base = {"inverter_topology": "independent", **TEMPLATES}
    extra = {"name": "B", **B_TEMPLATES, **B_POWER}
    settings_lists.check_topology({**base, "extra_inverters": [extra]})  # none
    settings_lists.check_topology(
        {**base, flag: "switch.a_{n}", "extra_inverters": [{**extra, flag: "switch.b_{n}"}]}
    )  # all
    master_only = {**base, flag: "switch.a_{n}", "extra_inverters": [extra]}
    slave_only = {**base, "extra_inverters": [{**extra, flag: "switch.b_{n}"}]}
    for opts in (master_only, slave_only):
        with pytest.raises(ValueError, match="шаблон флага заряда из сети должен быть задан"):
            settings_lists.check_topology(opts)
    with pytest.raises(ValueError, match="grid-charge flag template"):
        settings_lists.check_topology(slave_only, lang="en")
    # Parallel slaves follow the master: only the master's template matters.
    settings_lists.check_topology({**master_only, "inverter_topology": "parallel"})


def test_independent_rejects_zone_entities_shared_by_two_inverters():
    """A copied row with the master's templates would write the master twice."""
    base = {"inverter_topology": "independent", "tou_zones": 6, **TEMPLATES}
    with pytest.raises(ValueError, match="Сущность number.inv_program_1_soc указана у двух инверторов"):
        settings_lists.check_topology({**base, "extra_inverters": [{"name": "B", **TEMPLATES, **B_POWER}]})
    mixed = {"name": "B", **B_TEMPLATES, **B_POWER, "tou_time_entity_template": "select.inv_program_{n}_time"}
    with pytest.raises(ValueError, match="Entity select.inv_program_1_time is set on two inverters"):
        settings_lists.check_topology({**base, "extra_inverters": [mixed]}, lang="en")
    flag = "tou_grid_charge_entity_template"
    same_flag = {**base, flag: "switch.a_{n}", "extra_inverters": [{"name": "B", **B_TEMPLATES, **B_POWER, flag: "switch.a_{n}"}]}
    with pytest.raises(ValueError, match=r"switch.a_1 указана у двух инверторов \(tou_grid_charge_entity_template\)"):
        settings_lists.check_topology(same_flag)
    settings_lists.check_topology({**base, "extra_inverters": [{"name": "B", **B_TEMPLATES, **B_POWER}]})
    # Parallel slaves follow the master: their zone templates are never used.
    settings_lists.check_topology(
        {**base, "inverter_topology": "parallel", "extra_inverters": [{"name": "B", **TEMPLATES, **B_POWER}]}
    )


def test_runtime_reports_shared_zone_entities(fake_site):  # noqa: F811
    _setup(
        fake_site,
        "independent",
        tou_soc_entity_template="number.inverter_program_{n}_soc",
        tou_time_entity_template="time.inverter_program_{n}_time",
    )
    fake_site["setup"](apply_mode=True)
    report = pipeline.run()
    assert not [s for s in fake_site["services"] if s[1] in ("set_value", "select_option", "turn_on", "turn_off")]
    assert any(
        "number.inverter_program_1_soc указана у двух инверторов" in n
        for n in report["data"]["inverter_state_fallback"]
    )


@pytest.mark.parametrize("topology", ["parallel", "independent"])
def test_extra_inverter_without_power_sensor_rejected(topology):
    extra = {"name": "B", **B_TEMPLATES, "entity_battery_soc": "sensor.b_soc", "entity_export_counter": "sensor.b_export"}
    opts = {"inverter_topology": topology, **TEMPLATES, "extra_inverters": [extra]}
    with pytest.raises(ValueError, match="У инвертора «B» не задан ни один датчик мощности"):
        settings_lists.check_topology(opts)
    with pytest.raises(ValueError, match="Inverter «B» has no power sensor"):
        settings_lists.check_topology(opts, lang="en")
    with pytest.raises(ValueError, match="не задан ни один датчик мощности"):
        settings_lists.check_topology({**opts, "extra_inverters": [{**extra, "entity_pv_power": "none"}]})
    for key in ("entity_load_power", "entity_pv_power", "entity_battery_power", "entity_grid_power"):
        settings_lists.check_topology({**opts, "extra_inverters": [{**extra, key: "sensor.b_power"}]})
    settings_lists.check_topology({**opts, "extra_inverters": [{**extra, "entity_grid_power": "0"}]})
