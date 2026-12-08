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


def test_compact_keeps_the_owners_choices_only():
    found = discovery.discover(_registry(), STATES, CORE)
    stored = {
        **options_meta.DEFAULTS,  # an older version saved every option
        "min_soc_pct": 25.0,
        "max_soc_pct": 95.0,  # hidden but chosen: stays
        "entity_pv_power": "sensor.deye_pv_power",  # same as found: automatic now
        "latitude": 50.45,
    }
    kept, dropped = discovery.compact(stored, found)
    assert kept == {
        **{key: stored[key] for key in options_meta.VISIBLE},
        "max_soc_pct": 95.0,
        "tou_grid_charge_entity_template": "none",  # empty meant "leave the flags alone"
    }
    assert "entity_pv_power" in dropped and "latitude" in dropped and "run_time" in dropped
    after = discovery.effective(kept, found)
    # The old version read the empty template as "leave the flags alone": still so.
    assert after["tou_grid_charge_entity_template"] == ""
    assert after["max_soc_pct"] == 95.0 and after["min_soc_pct"] == 25.0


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
    assert extra["name"] == "Deye B"
    assert extra["entity_battery_soc"] == "sensor.b_soc"
    assert extra["tou_soc_entity_template"] == "number.b_p{n}_soc"
    assert extra["tou_grid_charge_entity_template"] == "select.b_p{n}_chg"
    assert "entity_grid_status" not in extra and "entity_battery_soh" not in extra
    # an unfound extra key is an empty string
    c = _cand("c", "Deye C", "sensor.c_soc", zones=False)
    assert discovery.set_options([a, c], "a", "parallel")["extra_inverters"][0][
        "tou_soc_entity_template"
    ] == ""


def test_extra_names_are_unique():
    a = _cand("a", "Инвертор 1", "sensor.a_soc")
    b = _cand("b", "Инвертор 1", "sensor.b_soc")
    c = _cand("c", "Инвертор 1", "sensor.c_soc")
    d = _cand("d", "Deye", "sensor.d_soc")
    e = _cand("e", "Deye", "sensor.e_soc")
    opts = discovery.set_options([a, b, c, d, e], "a", "parallel")
    assert [x["name"] for x in opts["extra_inverters"]] == [
        "Инвертор 1 (2)",
        "Инвертор 1 (3)",
        "Deye",
        "Deye (2)",
    ]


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
    assert saved["extra_inverters"][0]["name"] == "B"
    c = _cand("c", "C", "sensor.c_soc", grid_charge=False)
    with pytest.raises(ValueError):
        pipeline.apply_discovery_set([a, c], "a", "independent")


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
    assert [e["name"] for e in opts["extra_inverters"]] == ["B"]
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
        "Будут удалены дополнительные инверторы: Инвертор 3 — история нагрузки и PV пересоберётся для нового набора"
    ]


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
