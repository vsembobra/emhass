"""Options left empty are filled from ha-solarman entities and the HA config."""

import json
import sys
import threading
from pathlib import Path

import pytest
import yaml

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import discovery  # noqa: E402
import options_meta  # noqa: E402
import pipeline  # noqa: E402

ENTRY = "01JC4ZK8Q2M7T5YB3W9XRDHN6E"  # a config entry id (ULID, as HA makes them)
# Profile item (name, platform) -> entity id after the owner renamed the device "Deye".
ITEMS = {
    ("Load Power", "sensor"): "sensor.deye_load_power",
    ("Load UPS Power", "sensor"): "sensor.deye_load_ups_power",
    ("PV Power", "sensor"): "sensor.deye_pv_power",
    ("Battery Power", "sensor"): "sensor.deye_battery_power",
    ("Grid Power", "sensor"): "sensor.deye_grid_power",
    ("Battery", "sensor"): "sensor.deye_battery",
    ("Grid", "binary_sensor"): "binary_sensor.deye_grid",
    ("Grid L1 Voltage", "sensor"): "sensor.deye_grid_l1_voltage",
    ("Total Energy Export", "sensor"): "sensor.deye_total_energy_export",
    ("Battery SOH", "sensor"): "sensor.deye_battery_soh",
    ("Battery Capacity", "number"): "number.deye_battery_capacity",
    ("Battery Voltage", "sensor"): "sensor.deye_battery_voltage",
    ("Battery Grid Charging Current", "number"): "number.deye_battery_grid_charging_current",
    ("Battery Max Discharging Current", "number"): "number.deye_battery_max_discharging_current",
    ("Battery Control Mode", "select"): "select.deye_battery_control_mode",
    ("Device", "sensor"): "sensor.deye_device",
    **{(f"Program {n} SOC", "number"): f"number.deye_program_{n}_soc" for n in range(1, 7)},
    **{(f"Program {n} Time", "time"): f"time.deye_program_{n}_time" for n in range(1, 7)},
    **{
        (f"Program {n} Charging", "select"): f"select.deye_program_{n}_charging"
        for n in range(1, 7)
    },
}
STATES = {
    "number.deye_battery_capacity": {"state": "620"},
    "sensor.deye_battery_voltage": {"state": "52.36"},
    "number.deye_battery_grid_charging_current": {"state": "120"},
    "number.deye_battery_max_discharging_current": {"state": "350"},
    "select.deye_battery_control_mode": {"state": "Lithium"},
    "sensor.deye_device": {
        "state": "LV 3-Phase Hybrid Inverter",
        "attributes": {"Rated Power": 20000},
    },
}
CORE = {"latitude": 50.45, "longitude": 30.52, "time_zone": "Europe/Kyiv"}


def _registry(items=ITEMS, entry=ENTRY, **extra):
    """Registry entries the way ha-solarman makes them: unique_id = slug(entry_id + item key)."""
    return [
        {
            "entity_id": entity,
            "platform": "solarman",
            "config_entry_id": entry,
            "unique_id": f"{entry}_{name}_{platform}".lower().replace(" ", "_"),
            "original_name": name,
            "disabled_by": None,
            **extra,
        }
        for (name, platform), entity in items.items()
    ]


def test_renamed_deye_is_found_by_its_profile_items():
    found = discovery.discover(_registry(), STATES, CORE)["found"]
    assert found["entity_battery_power"] == "sensor.deye_battery_power"
    assert found["entity_battery_soc"] == "sensor.deye_battery"
    assert found["entity_critical_load_power"] == "sensor.deye_load_ups_power"
    assert found["entity_grid_status"] == "binary_sensor.deye_grid"
    assert found["entity_battery_soh"] == "sensor.deye_battery_soh"
    assert found["tou_zones"] == 6
    assert found["tou_soc_entity_template"] == "number.deye_program_{n}_soc"
    assert found["tou_time_entity_template"] == "time.deye_program_{n}_time"
    assert found["tou_grid_charge_entity_template"] == "select.deye_program_{n}_charging"


def test_inverter_settings_give_capacity_and_limits():
    found = discovery.discover(_registry(), STATES, None)["found"]
    assert found["capacity_kwh"] == pytest.approx(31.7)  # 620 Ah x 51.2 V
    assert found["max_charge_kw"] == pytest.approx(6.1)  # grid charging 120 A x 51.2 V
    assert found["max_discharge_kw"] == pytest.approx(17.9)  # 350 A x 51.2 V, under 20 kW
    small = {**STATES, "sensor.deye_device": {"state": "x", "attributes": {"Rated Power": 8000}}}
    found = discovery.discover(_registry(), small, None)["found"]
    assert found["max_discharge_kw"] == pytest.approx(8.0)  # the inverter's rating caps it


def test_high_voltage_pack_uses_its_own_voltage():
    states = {
        **STATES,
        "sensor.deye_battery_voltage": {"state": "409.6"},
        "number.deye_battery_capacity": {"state": "50"},
    }
    assert discovery.discover(_registry(), states, None)["found"]["capacity_kwh"] == pytest.approx(
        20.5
    )


def test_location_comes_from_the_home_assistant_config():
    result = discovery.discover([], {}, CORE)
    assert result["found"] == CORE
    assert result["source"]["time_zone"] == discovery.CORE


def test_single_phase_hybrid_backup_load_is_its_load_port():
    items = {k: v for k, v in ITEMS.items() if k[0] != "Load UPS Power"}
    found = discovery.discover(_registry(items), STATES, None)["found"]
    assert found["entity_critical_load_power"] == "sensor.deye_load_power"


def test_the_device_with_the_battery_wins_and_disabled_entities_are_skipped():
    meter = _registry({("Grid Power", "sensor"): "sensor.meter_grid_power"}, entry="01METER")
    disabled = _registry({("PV Power", "sensor"): "sensor.old_pv"}, entry=ENTRY, disabled_by="user")
    items = {k: v for k, v in ITEMS.items() if k[0] != "PV Power"}
    found = discovery.discover(meter + _registry(items) + disabled, STATES, None)["found"]
    assert found["entity_grid_power"] == "sensor.deye_grid_power"
    assert "entity_pv_power" not in found


def test_older_unique_ids_fall_back_to_the_item_name():
    registry = _registry()
    for entry in registry:
        entry["unique_id"] = "serial123_" + entry["entity_id"]  # some other format
    found = discovery.discover(registry, STATES, None)["found"]
    assert found["entity_battery_power"] == "sensor.deye_battery_power"


def test_other_integrations_find_nothing():
    registry = [dict(e, platform="sunsynk") for e in _registry()]
    assert discovery.discover(registry, STATES, None)["found"] == {}


def test_owner_value_wins_empty_stays_empty_and_none_switches_off():
    found = discovery.discover(_registry(), STATES, CORE)
    stored = {
        "capacity_kwh": 30.0,  # typed by the owner
        "entity_pv_power": "",  # left empty
        "entity_battery_soh": "none",  # switched off
        "min_soc_pct": 25.0,
    }
    opts = discovery.effective(stored, found)
    assert opts["capacity_kwh"] == 30.0
    assert opts["entity_pv_power"] == ""
    assert opts["entity_battery_soh"] == ""
    assert opts["latitude"] == options_meta.DEFAULTS["latitude"] and opts["min_soc_pct"] == 25.0
    assert opts["run_time"] == options_meta.DEFAULTS["run_time"]  # hidden: built-in value
    sources = discovery.sources(stored, found)
    assert sources["capacity_kwh"] == "manual"
    assert sources["entity_pv_power"] == "default"
    assert sources["latitude"] == "default"
    assert sources["run_time"] == "default"


def test_without_discovery_the_defaults_apply():
    opts = discovery.effective({"min_soc_pct": 25.0}, None)
    assert opts == {**options_meta.DEFAULTS, "min_soc_pct": 25.0}


def _supervisor(monkeypatch, tmp_path, stored):
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    monkeypatch.setenv("SUPERVISOR_TOKEN", "x")
    (tmp_path / "options.json").write_text(json.dumps(stored), encoding="utf-8")
    posted = []

    class Response:
        def __init__(self, payload):
            self.payload = payload

        def read(self):
            return json.dumps(self.payload).encode()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout=0, **kw):
        if request.full_url.endswith("/addons/self/info"):
            return Response({"result": "ok", "data": {"options": dict(stored)}})
        body = json.loads(request.data)
        posted.append(body["options"])
        stored.clear()
        stored.update(body["options"])
        return Response({"result": "ok"})

    monkeypatch.setattr(pipeline.urllib.request, "urlopen", fake_urlopen)
    return posted


def test_reading_options_preserves_saved_settings_and_never_posts(monkeypatch, tmp_path):
    stored = dict(options_meta.DEFAULTS, min_soc_pct=25.0)
    posted = _supervisor(monkeypatch, tmp_path, stored)
    discovery.save(tmp_path, discovery.discover(_registry(), STATES, CORE))
    before = dict(stored)
    assert pipeline.options()["entity_battery_power"] == ""
    assert pipeline.stored_options() == before
    assert posted == []


def test_clearing_an_option_does_not_resume_automatic_discovery(monkeypatch, tmp_path):
    stored = {"min_soc_pct": 25.0, "capacity_kwh": 30.0}
    posted = _supervisor(monkeypatch, tmp_path, stored)
    discovery.save(tmp_path, discovery.discover(_registry(), STATES, CORE))
    result = pipeline.update_options({"capacity_kwh": ""})
    assert result["cleared"] == ["capacity_kwh"]
    assert posted[-1] == {"min_soc_pct": 25.0}
    assert pipeline.options()["capacity_kwh"] == options_meta.DEFAULTS["capacity_kwh"]


def test_an_option_cleared_in_the_settings_leaves_the_file(monkeypatch, tmp_path):
    stored = {"min_soc_pct": 25.0}
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    (tmp_path / "options.json").write_text(json.dumps({"min_soc_pct": 25.0, "capacity_kwh": 30.0}))
    monkeypatch.setattr(pipeline, "supervisor_options", lambda: dict(stored))
    pipeline.sync_options()
    assert pipeline.stored_options() == {"min_soc_pct": 25.0}


def test_explicit_search_reports_unavailable_ha_without_using_old_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    old = discovery.discover(_registry(), STATES, CORE)
    old["checked_utc"] = "2026-01-01T00:00:00+00:00"  # stale
    discovery.save(tmp_path, old)

    def away(*args, **kwargs):
        raise OSError("Home Assistant restarting")

    monkeypatch.setattr(pipeline, "ha_get", away)
    monkeypatch.setattr(pipeline, "_ws_request", away)
    with pytest.raises(OSError, match="Home Assistant restarting"):
        pipeline.search_entities()


def test_settings_list_only_the_owners_decisions():
    config = yaml.safe_load((ADDON / "config.yaml").read_text(encoding="utf-8"))
    assert list(config["options"]) == list(options_meta.VISIBLE)
    assert all(config["options"][k] == options_meta.DEFAULTS[k] for k in config["options"])
    assert set(config["schema"]) == set(options_meta.DEFAULTS)
    hidden = [k for k in config["schema"] if k not in options_meta.VISIBLE]
    assert all(str(config["schema"][k]).endswith("?") for k in hidden)
    for lang in ("ru", "en"):
        assert set(config["translations"][lang]["configuration"]) >= set(options_meta.DEFAULTS)


# ---- several inverters on one battery ----


def _cand(cid, label, soc, zones=True, grid_charge=True, **found):
    base = {
        "entity_load_power": f"sensor.{cid}_load",
        "entity_critical_load_power": f"sensor.{cid}_ups",
        "entity_pv_power": f"sensor.{cid}_pv",
        "entity_battery_power": f"sensor.{cid}_bp",
        "entity_grid_power": f"sensor.{cid}_grid",
        "entity_export_counter": f"sensor.{cid}_exp",
        "entity_battery_soc": soc,
        "entity_grid_status": f"binary_sensor.{cid}_gs",
    }
    if zones:
        base |= {
            "tou_zones": 6,
            "tou_soc_entity_template": f"number.{cid}_p{{n}}_soc",
            "tou_time_entity_template": f"time.{cid}_p{{n}}_time",
        }
        if grid_charge:
            base["tou_grid_charge_entity_template"] = f"select.{cid}_p{{n}}_chg"
    base.update(found)
    return {
        "id": cid,
        "label": label,
        "found": base,
        "options": discovery.candidate_options(base),
    }


def test_two_candidates_make_master_and_extra():
    a = _cand("a", "Deye A", "sensor.a_soc", capacity_kwh=31.8)
    b = _cand("b", "Deye B", "sensor.b_soc", capacity_kwh=31.8)
    opts = discovery.set_options([a, b], "a", "independent")
    assert opts["entity_battery_soc"] == "sensor.a_soc"
    assert opts["inverter_topology"] == "independent"
    (extra,) = opts["extra_inverters"]
    assert extra["name"] == "Инвертор 2"
    assert extra["entity_battery_soc"] == "sensor.b_soc"
    assert extra["tou_soc_entity_template"] == "number.b_p{n}_soc"
    assert extra["tou_grid_charge_entity_template"] == "select.b_p{n}_chg"
    assert "entity_grid_status" not in extra and "entity_battery_soh" not in extra
    # an unfound extra key is an empty string
    c = _cand("c", "Deye C", "sensor.c_soc", zones=False)
    assert discovery.set_options([a, c], "a", "parallel")["extra_inverters"][0][
        "tou_soc_entity_template"
    ] == ""


def test_unmatched_extras_get_default_names_in_both_languages():
    cands = [_cand(x, "Deye", f"sensor.{x}_soc") for x in "abc"]
    ru = discovery.set_options(cands, "a", "parallel")
    assert [x["name"] for x in ru["extra_inverters"]] == ["Инвертор 2", "Инвертор 3"]
    en = discovery.set_options(cands, "a", "parallel", lang="en")
    assert [x["name"] for x in en["extra_inverters"]] == ["Inverter 2", "Inverter 3"]


def test_matched_extra_keeps_its_name_and_defaults_avoid_it():
    a, b, c = (_cand(x, "Deye", f"sensor.{x}_soc") for x in "abc")
    stored = [{"name": "Инвертор 2", "entity_battery_soc": "sensor.c_soc"}]
    opts = discovery.set_options([a, b, c], "a", "parallel", stored)
    # c keeps its name (inverter 2); the unmatched b takes the next free number
    assert [x["name"] for x in opts["extra_inverters"]] == ["Инвертор 3", "Инвертор 2"]
    named = [{"name": "Гараж", "entity_battery_soc": "sensor.b_soc"}]
    opts = discovery.set_options([a, b], "a", "parallel", named)
    assert opts["extra_inverters"][0]["name"] == "Гараж"


def test_match_falls_back_to_load_power_entity():
    a = _cand("a", "A", "sensor.a_soc")
    b = _cand("b", "B", "sensor.b_soc")
    stored = [{"name": "Дом", "entity_battery_soc": "", "entity_load_power": "sensor.b_load"}]
    assert discovery.set_options([a, b], "a", "parallel", stored)["extra_inverters"][0]["name"] == "Дом"
    other = [{"name": "Дом", "entity_battery_soc": "sensor.zzz", "entity_load_power": "sensor.b_load"}]
    assert discovery.set_options([a, b], "a", "parallel", other)["extra_inverters"][0]["name"] == "Инвертор 2"


def test_independent_flags_found_on_some_only_are_cleared_and_valid():
    import settings_lists

    a = _cand("a", "A", "sensor.a_soc")
    b = _cand("b", "B", "sensor.b_soc", grid_charge=False)
    opts = discovery.set_options([a, b], "a", "independent")
    assert opts["tou_grid_charge_entity_template"] == "none"
    assert opts["extra_inverters"][0]["tou_grid_charge_entity_template"] == ""
    settings_lists.check_topology(opts)
    full = discovery.set_options([a, _cand("c", "C", "sensor.c_soc")], "a", "independent")
    assert full["tou_grid_charge_entity_template"] == "select.a_p{n}_chg"
    parallel = discovery.set_options([a, b], "a", "parallel")
    assert parallel["tou_grid_charge_entity_template"] == "select.a_p{n}_chg"


def test_device_names_label_candidates():
    registry = [
        {"platform": "solarman", "config_entry_id": f"E{n}", "device_id": f"D{n}",
         "entity_id": f"sensor.s{n}_soc", "unique_id": f"E{n}_battery_sensor"}
        for n in (1, 2)
    ]
    states = {"sensor.s1_soc": {"state": "55", "attributes": {"friendly_name": "Battery"}},
              "sensor.s2_soc": {"state": "57", "attributes": {"friendly_name": "Battery"}}}
    devices = [{"id": "D1", "name": "Deye", "name_by_user": "Дом"}, {"id": "D2", "name": "Deye 2"}]
    result = discovery.discover(registry, states, None, devices=devices)
    assert [c["label"] for c in result["candidates"]] == ["Дом", "Deye 2"]
    assert result["candidates"][0]["soc_value"] == 55.0
    plain = discovery.discover(registry, states, None)
    assert [c["label"] for c in plain["candidates"]] == ["Battery", "Battery"]
    bare = discovery.discover(registry, {}, None)
    assert [c["label"] for c in bare["candidates"]] == ["sensor.s1_soc", "sensor.s2_soc"]
    assert bare["candidates"][0]["soc_value"] is None


def test_default_master_is_candidate_with_zones():
    a = _cand("a", "A", "sensor.a_soc", zones=False)
    b = _cand("b", "B", "sensor.b_soc")
    opts = discovery.set_options([a, b], "", "parallel")
    assert opts["entity_battery_soc"] == "sensor.b_soc"
    assert opts["extra_inverters"][0]["entity_battery_soc"] == "sensor.a_soc"
    nozones = discovery.set_options([a, _cand("c", "C", "sensor.c_soc", zones=False)], None, "parallel")
    assert nozones["entity_battery_soc"] == "sensor.a_soc"


def test_summed_limits_each_capped_by_rated_power():
    a = _cand("a", "A", "sensor.a_soc", capacity_kwh=30.0, max_charge_kw=5.0, max_discharge_kw=6.0)
    b = _cand("b", "B", "sensor.b_soc", capacity_kwh=30.0, max_charge_kw=4.0, max_discharge_kw=7.5)
    opts = discovery.set_options([a, b], "a", "parallel")
    assert opts["max_charge_kw"] == 9.0
    assert opts["max_discharge_kw"] == 13.5
    # a missing value on one candidate leaves the master's value
    c = _cand("c", "C", "sensor.c_soc", capacity_kwh=30.0, max_charge_kw=4.0)
    opts = discovery.set_options([a, c], "a", "parallel")
    assert opts["max_charge_kw"] == 9.0
    assert opts["max_discharge_kw"] == 6.0


def test_capacity_not_summed_limits_summed():
    a = _cand("a", "A", "sensor.a_soc", capacity_kwh=30.0, max_charge_kw=5.0)
    b = _cand("b", "B", "sensor.b_soc", capacity_kwh=12.0, max_charge_kw=5.0)
    opts = discovery.set_options([a, b], "a", "parallel")
    assert opts["capacity_kwh"] == 30.0
    assert opts["max_charge_kw"] == 10.0
    opts = discovery.set_options([a, b], "b", "parallel")
    assert opts["capacity_kwh"] == 12.0


def test_single_candidate_forces_single_topology():
    a = _cand("a", "A", "sensor.a_soc")
    opts = discovery.set_options([a], "a", "independent")
    assert opts["inverter_topology"] == "single"
    assert opts["extra_inverters"] == []
    assert opts["entity_battery_soc"] == "sensor.a_soc"


def test_unknown_master_is_rejected():
    a = _cand("a", "A", "sensor.a_soc")
    b = _cand("b", "B", "sensor.b_soc")
    with pytest.raises(ValueError):
        discovery.set_options([a, b], "zzz", "parallel")


def test_shared_battery_hint_true_and_false():
    a = _cand("a", "A", "sensor.a_soc", capacity_kwh=30.0)
    b = _cand("b", "B", "sensor.b_soc")
    states = {"sensor.a_soc": {"state": "55"}, "sensor.b_soc": {"state": "56.5"}}
    hint = discovery.shared_battery_hint([a, b], states)
    assert hint == {"shared": True, "soc": {"a": 55.0, "b": 56.5}}
    far = {"sensor.a_soc": {"state": "55"}, "sensor.b_soc": {"state": "70"}}
    assert discovery.shared_battery_hint([a, b], far)["shared"] is False
    unknown = {"sensor.a_soc": {"state": "55"}, "sensor.b_soc": {"state": "unavailable"}}
    assert discovery.shared_battery_hint([a, b], unknown)["shared"] is False
    b2 = _cand("b", "B", "sensor.b_soc", capacity_kwh=12.0)
    assert discovery.shared_battery_hint([a, b2], states)["shared"] is False


def _two_device_registry():
    first = _registry(entry="e1", device_id="d1")
    second = _registry(
        {k: v.replace("deye_", "deye2_") for k, v in ITEMS.items()}, entry="e2", device_id="d2"
    )
    return first + second


def test_discover_adds_shared_battery_only_for_two_or_more():
    states = {
        **STATES,
        "sensor.deye_battery": {"state": "50"},
        "sensor.deye2_battery": {"state": "51"},
    }
    two = discovery.discover(_two_device_registry(), states, CORE)
    assert len(two["candidates"]) == 2
    assert two["shared_battery"]["shared"] is True
    one = discovery.discover(_registry(), STATES, CORE)
    assert "shared_battery" not in one
    assert "shared_battery" not in discovery.discover([], {}, None)


def test_old_single_candidate_body_still_works(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    (tmp_path / "options.json").write_text("{}")
    saved = {}
    monkeypatch.setattr(pipeline, "supervisor_options", lambda: None)
    monkeypatch.setattr(pipeline, "_post_options", lambda opts: saved.update(opts))
    candidate = discovery.discover(_registry(), STATES, CORE)["candidates"][0]
    pipeline.apply_discovery(candidate)
    assert saved["inverter_topology"] == "single"
    assert saved["extra_inverters"] == []
    assert saved["entity_battery_soc"] == "sensor.deye_battery"


def test_apply_set_saves_extras_and_rejects_invalid_topology(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    (tmp_path / "options.json").write_text("{}")
    saved = {}
    monkeypatch.setattr(pipeline, "supervisor_options", lambda: None)
    monkeypatch.setattr(pipeline, "_post_options", lambda opts: saved.update(opts))
    a = _cand("a", "A", "sensor.a_soc")
    b = _cand("b", "B", "sensor.b_soc")
    pipeline.apply_discovery_set([a, b], "a", "independent")
    assert saved["inverter_topology"] == "independent"
    assert saved["extra_inverters"][0]["name"] == "Инвертор 2"
    c = _cand("c", "C", "sensor.c_soc", grid_charge=False)
    # flags on some inverters only: saved with flag control off, not rejected
    pipeline.apply_discovery_set([a, c], "a", "independent")
    assert saved["tou_grid_charge_entity_template"] == "none"
    assert saved["extra_inverters"][0]["tou_grid_charge_entity_template"] == ""


def _current_set(tmp_path, monkeypatch, **stored):
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    (tmp_path / "options.json").write_text(json.dumps(stored))
    return (tmp_path / "options.json").read_text()


def test_discovery_preview_shows_the_full_result_and_saves_nothing(tmp_path, monkeypatch):
    original = _current_set(tmp_path, monkeypatch)
    a = _cand("a", "A", "sensor.a_soc", max_charge_kw=5.0, max_discharge_kw=6.0)
    b = _cand("b", "B", "sensor.b_soc", max_charge_kw=4.0, max_discharge_kw=7.5)
    preview = pipeline.discovery_preview([a, b], "a", "parallel")
    opts = preview["options"]
    assert opts == discovery.set_options([a, b], "a", "parallel")
    assert opts["inverter_topology"] == "parallel"
    assert [e["name"] for e in opts["extra_inverters"]] == ["Инвертор 2"]
    assert (opts["max_charge_kw"], opts["max_discharge_kw"]) == (9.0, 13.5)
    assert preview["warnings"] == ["Схема сменится: «Один инвертор» → «Параллельно»"]
    assert (tmp_path / "options.json").read_text() == original


def test_discovery_preview_warns_when_extras_would_be_removed(tmp_path, monkeypatch):
    _current_set(
        tmp_path,
        monkeypatch,
        inverter_topology="independent",
        extra_inverters=[{"name": "Инвертор 2"}, {"name": "Инвертор 3"}],
    )
    a = _cand("a", "A", "sensor.a_soc")
    single = pipeline.discovery_preview([a], "", "single")
    assert single["options"]["inverter_topology"] == "single"
    assert single["options"]["extra_inverters"] == []
    assert single["warnings"] == [
        "Схема сменится: «Независимо» → «Один инвертор»",
        "Будут удалены дополнительные инверторы: Инвертор 2, Инвертор 3 — история нагрузки и PV пересоберётся для нового набора",
    ]
    en = pipeline.discovery_preview([a], "", "single", "en")["warnings"]
    assert en[1].startswith("Saving removes the extra inverters: Инвертор 2, Инвертор 3")
    b = _cand("b", "Инвертор 2", "sensor.b_soc")
    kept = pipeline.discovery_preview([a, b], "a", "independent")
    assert kept["warnings"] == [
        "Будут удалены дополнительные инверторы: Инвертор 2, Инвертор 3 — история нагрузки и PV пересоберётся для нового набора"
    ]


def test_discovery_preview_matches_by_sensor_not_by_name(tmp_path, monkeypatch):
    _current_set(
        tmp_path,
        monkeypatch,
        inverter_topology="parallel",
        extra_inverters=[
            {"name": "Гараж", "entity_battery_soc": "sensor.b_soc"},
            {"name": "Старый", "entity_battery_soc": "sensor.gone_soc"},
        ],
    )
    a = _cand("a", "A", "sensor.a_soc")
    b = _cand("b", "Другое имя устройства", "sensor.b_soc")
    preview = pipeline.discovery_preview([a, b], "a", "parallel")
    assert preview["options"]["extra_inverters"][0]["name"] == "Гараж"
    assert preview["warnings"] == [
        "Будут удалены дополнительные инверторы: Старый — история нагрузки и PV пересоберётся для нового набора"
    ]


def test_discovery_preview_warns_when_flags_are_turned_off(tmp_path, monkeypatch):
    _current_set(tmp_path, monkeypatch)
    a = _cand("a", "A", "sensor.a_soc")
    b = _cand("b", "B", "sensor.b_soc", grid_charge=False)
    ru = pipeline.discovery_preview([a, b], "a", "independent")
    assert "Флаг заряда из сети найден не у всех инверторов — управление флагами выключено" in ru["warnings"]
    en = pipeline.discovery_preview([a, b], "a", "independent", "en")
    assert "The grid-charge flag was not found on every inverter — flag control is turned off" in en["warnings"]
    ok = pipeline.discovery_preview([a, _cand("c", "C", "sensor.c_soc")], "a", "independent")
    assert not any("Флаг" in w for w in ok["warnings"])


def test_discovery_preview_endpoint(tmp_path, monkeypatch):
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    import main

    _current_set(tmp_path, monkeypatch, inverter_topology="parallel", extra_inverters=[{"name": "Old"}])
    monkeypatch.setattr(main, "DATA", tmp_path)
    saved = []
    monkeypatch.setattr(pipeline, "_post_options", lambda opts: saved.append(opts))
    a = _cand("a", "A", "sensor.a_soc")
    b = _cand("b", "B", "sensor.b_soc")

    class Done:
        def status(self):
            return {"running": False, "result": {"candidates": [a, b]}, "error": None}

    monkeypatch.setattr(main, "SEARCH", Done())
    server = ThreadingHTTPServer(("127.0.0.1", 0), main.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def post(body):
        request = urllib.request.Request(
            base + "/api/discovery/preview",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.load(response)

    try:
        one = post({"candidate_id": "b"})
        assert one["options"]["entity_battery_soc"] == "sensor.b_soc"
        assert one["options"]["extra_inverters"] == []
        assert len(one["warnings"]) == 2
        both = post({"candidate_ids": ["a", "b"], "master_id": "a", "topology": "independent", "lang": "en"})
        assert both["options"]["inverter_topology"] == "independent"
        assert both["warnings"][0] == "The topology changes: «Parallel» → «Independent»"
        with pytest.raises(urllib.error.HTTPError) as error:
            post({"candidate_id": "zzz"})
        assert error.value.code == 400
    finally:
        server.shutdown()
        server.server_close()
    assert saved == []


def test_new_master_that_was_a_stored_extra_is_not_removed():
    a, b = _cand("a", "A", "sensor.a_soc"), _cand("b", "B", "sensor.b_soc")
    stored = [{"name": "Гараж", "entity_battery_soc": "sensor.b_soc"}]
    # b, the old extra, becomes the master: it stays in the set.
    assert discovery.removed_extras([a, b], "b", stored) == []
    assert discovery.removed_extras([b], "", stored) == []
    by_load = [{"name": "Гараж", "entity_battery_soc": "", "entity_load_power": "sensor.b_load"}]
    assert discovery.removed_extras([a, b], "b", by_load) == []
    assert discovery.removed_extras([a], "", stored) == ["Гараж"]


def test_removed_extra_without_a_name_gets_its_default_name():
    a = _cand("a", "A", "sensor.a_soc")
    stored = [{"name": "Гараж", "entity_battery_soc": "sensor.x_soc"}, {"name": " ", "entity_battery_soc": "sensor.y_soc"}]
    assert discovery.removed_extras([a], "", stored) == ["Гараж", "Инвертор 3"]
    assert discovery.removed_extras([a], "", stored, lang="en") == ["Гараж", "Inverter 3"]


def test_extras_match_entities_ignoring_case_and_spaces():
    a, b = _cand("a", "A", "sensor.a_soc"), _cand("b", "B", "sensor.b_soc")
    stored = [{"name": "Гараж", "entity_battery_soc": " Sensor.B_SOC "}]
    assert discovery.set_options([a, b], "a", "parallel", stored)["extra_inverters"][0]["name"] == "Гараж"
    assert discovery.removed_extras([a, b], "a", stored) == []
    by_load = [{"name": "Дом", "entity_battery_soc": "", "entity_load_power": "SENSOR.b_load"}]
    assert discovery.removed_extras([a, b], "a", by_load) == []


def test_shared_battery_hint_says_why_not_shared():
    a = _cand("a", "A", "sensor.a_soc", capacity_kwh=30.0)
    b = _cand("b", "B", "sensor.b_soc")
    far = {"sensor.a_soc": {"state": "55"}, "sensor.b_soc": {"state": "70"}}
    assert discovery.shared_battery_hint([a, b], far)["reason"] == "soc_differs"
    unknown = {"sensor.a_soc": {"state": "55"}, "sensor.b_soc": {"state": "unavailable"}}
    assert discovery.shared_battery_hint([a, b], unknown)["reason"] == "soc_missing"
    b2 = _cand("b", "B", "sensor.b_soc", capacity_kwh=12.0)
    states = {"sensor.a_soc": {"state": "55"}, "sensor.b_soc": {"state": "56"}}
    assert discovery.shared_battery_hint([a, b2], states)["reason"] == "capacity_differs"
    assert "reason" not in discovery.shared_battery_hint([a, b], states)


# -- site location -------------------------------------------------------------


def test_no_built_in_site_location():
    for key in discovery.LOCATION_KEYS:
        assert options_meta.DEFAULTS[key] is None


def test_an_unset_location_comes_from_home_assistant():
    opts = discovery.effective({"min_soc_pct": 25.0}, None, CORE)
    assert {key: opts[key] for key in discovery.LOCATION_KEYS} == CORE
    sources = discovery.sources({"min_soc_pct": 25.0}, None, CORE)
    assert all(sources[key] == discovery.CORE for key in discovery.LOCATION_KEYS)
    assert not set(discovery.missing_required(opts)) & set(discovery.LOCATION_KEYS)


def test_the_owners_location_wins_over_home_assistant():
    stored = {"latitude": 1.5, "longitude": 2.5, "time_zone": "UTC"}
    opts = discovery.effective(stored, None, CORE)
    assert opts["latitude"] == 1.5 and opts["longitude"] == 2.5 and opts["time_zone"] == "UTC"
    sources = discovery.sources(stored, None, CORE)
    assert all(sources[key] == "manual" for key in discovery.LOCATION_KEYS)


def test_an_empty_stored_location_still_takes_home_assistants():
    opts = discovery.effective({"latitude": "", "time_zone": " "}, None, CORE)
    assert opts["latitude"] == CORE["latitude"] and opts["time_zone"] == CORE["time_zone"]
    assert discovery.sources({"latitude": ""}, None, CORE)["latitude"] == discovery.CORE


def test_without_any_location_the_run_asks_for_one():
    opts = discovery.effective({}, None, None)
    missing = discovery.missing_required(opts)
    assert all(key in missing for key in discovery.LOCATION_KEYS)


def test_load_options_uses_the_saved_home_assistant_location(tmp_path):
    (tmp_path / "options.json").write_text(json.dumps({"min_soc_pct": 25.0}))
    assert discovery.load_options(tmp_path)["latitude"] is None
    assert discovery.save_ha_location(tmp_path, {**CORE, "unit_system": {}}) == CORE
    opts = discovery.load_options(tmp_path)
    assert {key: opts[key] for key in discovery.LOCATION_KEYS} == CORE
    # A config without a location keeps the last one Home Assistant gave.
    assert discovery.save_ha_location(tmp_path, {"latitude": 0, "longitude": 0}) == {}
    assert discovery.load_options(tmp_path)["longitude"] == CORE["longitude"]


def test_clearing_a_location_field_hands_it_back_to_home_assistant():
    filtered, cleared, _, errors = pipeline._check_changes(
        {"latitude": "", "time_zone": "  "}, "ru"
    )
    assert not errors and not filtered
    assert sorted(cleared) == ["latitude", "time_zone"]


def _ct_device(phases, *, device="a", deye=False):
    sensors = {"Battery": "soc", "Load Power": "load"}
    if deye:
        sensors.update({"Device": "device", "External Power": "external", "Output L1 Power": "output"})
    else:
        sensors["Load UPS Power"] = "ups"
    for n in range(1, phases + 1):
        sensors[f"External CT{n} Power"] = f"out{n}"
        sensors[f"Grid L{n} Power" if deye else f"Internal CT{n} Power"] = f"in{n}"
    items = {(name, "sensor"): f"sensor.{device}_{role}" for name, role in sensors.items()}
    states = {e: {"state": "0", "attributes": {"unit_of_measurement": "W"}} for e in items.values()}
    if deye:
        states[f"sensor.{device}_device"] = {"state": "Single-Phase Hybrid Inverter"}
    return _registry(items, device_id=device), states


@pytest.mark.parametrize("phases", [1, 2, 3])
def test_discovery_ct_follows_profile_after_rename_and_keeps_ups(phases):
    registry, states = _ct_device(phases)
    states["sensor.a_in1"]["state"] = "-1550"
    registry += _registry({("External CT1 Current", "sensor"): "sensor.amps"}, device_id="a")
    result = discovery.discover(registry[::-1], states, None)
    candidate = result["candidates"][0]
    pairs = ", ".join(f"sensor.a_out{n} sensor.a_in{n}" for n in range(1, phases + 1))
    assert candidate["found"]["ct_power_pairs"] == pairs
    assert candidate["source"]["ct_power_pairs"] == discovery.SOLARMAN
    assert candidate["labels"]["ct_power_pairs"]["label"]
    assert candidate["options"]["entity_critical_load_power"] == "sensor.a_ups"


@pytest.mark.parametrize("phases", [1, 2])
def test_single_and_split_phase_deye_grid_port_is_not_the_grid_total(phases, tmp_path, monkeypatch):
    registry, states = _ct_device(phases, deye=True)
    registry += _registry({("Grid Power", "sensor"): "sensor.grid_total"}, device_id="a")
    candidate = discovery.discover(registry, states, None)["candidates"][0]
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    (tmp_path / "options.json").write_text("{}")
    monkeypatch.setattr(pipeline, "supervisor_options", lambda: None)
    saved = {}
    monkeypatch.setattr(pipeline, "_post_options", lambda opts: saved.update(opts))
    preview = pipeline.discovery_preview([candidate], "", "single")
    assert not saved and any("CT" in w for w in preview["warnings"])
    pipeline.apply_discovery(candidate)
    assert saved["ct_power_pairs"] == preview["options"]["ct_power_pairs"]
    ent = pipeline.resolve_entities(pipeline.options())
    assert ent["ct_backup"]
    assert ent["ct_pairs"] == [[f"sensor.a_out{n}", f"sensor.a_in{n}"] for n in range(1, phases + 1)]


@pytest.mark.parametrize("fault", ["missing", "disabled", "gap", "amps", "scale", "unknown", "duplicate", "third_phase"])
def test_discovery_never_uses_partial_or_ambiguous_ct(fault):
    registry, states = _ct_device(3)
    if fault == "missing":
        registry.pop()
    elif fault == "disabled":
        for row in registry[-2:]:
            row["disabled_by"] = "user"
    elif fault == "gap":
        del registry[-4:-2]
    elif fault == "duplicate":
        registry.append({**registry[-1], "entity_id": "sensor.other"})
    elif fault == "third_phase":
        del registry[-2:]
        registry += _registry({("Load L3 Power", "sensor"): "sensor.phase3"}, device_id="a")
    else:
        states["sensor.a_in3"]["attributes"]["unit_of_measurement"] = {"amps": "A", "scale": "kW", "unknown": None}[fault]
    candidate = discovery.discover(registry, states, None)["candidates"][0]
    assert "ct_power_pairs" not in candidate["found"]
    assert candidate["options"]["ct_power_pairs"] == ""


def test_discovery_does_not_guess_internal_from_any_grid_sensor_or_mix_devices():
    first, states = _ct_device(1)
    second, more = _ct_device(1, device="b")
    first.pop()
    first += _registry({("Grid L1 Power", "sensor"): "sensor.bogus"}, device_id="a")
    states["sensor.bogus"] = states["sensor.a_in1"]
    a, b = discovery.discover(first + second, {**states, **more}, None)["candidates"]
    assert a["options"]["ct_power_pairs"] == ""
    assert b["options"]["ct_power_pairs"] == "sensor.b_out1 sensor.b_in1"
    assert discovery.set_options([a, b], b["id"], "parallel")["ct_power_pairs"] == ""


def test_discovery_solis_uses_direct_load_measurements_and_clears_previous_ct(tmp_path, monkeypatch):
    items = {("Battery", "sensor"): "sensor.soc", ("House Load Power", "sensor"): "sensor.house",
             ("Backup Load Power", "sensor"): "sensor.ups", ("Meter Active Power", "sensor"): "sensor.meter"}
    candidate = discovery.discover(_registry(items), {}, None)["candidates"][0]
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    (tmp_path / "options.json").write_text('{"ct_power_pairs":"sensor.old1 sensor.old2"}')
    saved = {}
    monkeypatch.setattr(pipeline, "supervisor_options", lambda: None)
    monkeypatch.setattr(pipeline, "_post_options", lambda opts: saved.update(opts))
    assert any("CT" in w for w in pipeline.discovery_preview([candidate], "", "single")["warnings"])
    pipeline.apply_discovery(candidate)
    assert not saved.get("ct_power_pairs")
    assert (saved["entity_load_power"], saved["entity_critical_load_power"]) == ("sensor.house", "sensor.ups")


def test_discovery_checks_device_phase_count_and_legacy_names(monkeypatch):
    registry, states = _ct_device(1)
    for row in registry:
        row["unique_id"] = "legacy"
    registry += _registry({("Device", "sensor"): "sensor.device"}, device_id="a")
    assert discovery.discover(registry, states, None)["found"]["ct_power_pairs"] == "sensor.a_out1 sensor.a_in1"
    states["sensor.device"] = {"attributes": {"Phases": 3}}
    candidate = discovery.discover(registry, states, None)["candidates"][0]
    monkeypatch.setattr(pipeline, "options", lambda: dict(options_meta.DEFAULTS))
    preview = pipeline.discovery_preview([candidate], "", "single", "en")
    assert preview["options"]["ct_power_pairs"] == ""
    assert any("every phase" in w for w in preview["warnings"])
