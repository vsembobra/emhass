"""End-to-end pipeline.run() against a fake Home Assistant (no network)."""

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import pipeline  # noqa: E402

from tests.fixture_clock import fixture_clock  # noqa: E402

ZONE_TIMES = ["00:00:00", "06:00:00", "10:00:00", "14:00:00", "18:00:00", "22:00:00"]


def default_options() -> dict:
    """Every option at its built-in value (the add-on settings list only the visible ones)."""
    config = yaml.safe_load((ADDON / "config.yaml").read_text(encoding="utf-8"))
    return {
        **pipeline.options_meta.DEFAULTS, **config["options"],
        # A made-up site: the add-on itself has no built-in location.
        "latitude": 41.0,
        "longitude": 29.0,
        "time_zone": "Europe/Istanbul",
        "floor_input_entity": "input_number.deye_soc_backup",
        "entity_load_power": "sensor.inverter_load_power",
        "entity_critical_load_power": "sensor.inverter_load_ups_power",
        "entity_pv_power": "sensor.inverter_pv_power",
        "entity_battery_power": "sensor.inverter_battery_power",
        "entity_grid_power": "sensor.inverter_grid_power",
        "entity_battery_soc": "sensor.inverter_battery",
        "entity_grid_status": "binary_sensor.inverter_grid",
        "entity_grid_voltage": "sensor.inverter_grid_l1_voltage",
        "entity_export_counter": "sensor.inverter_total_energy_export",
        "tou_soc_entity_template": "number.inverter_program_{n}_soc",
        "tou_time_entity_template": "time.inverter_program_{n}_time",
    }


@pytest.fixture
def fake_site(monkeypatch, tmp_path):
    """Run the pipeline in tmp_path with canned HA states and weather."""
    opts = default_options()
    # An empty fake history never saw a full charge, so the BMS calibration
    # would fire on every run; its own tests switch it on explicitly.
    opts["calibration_charge_enabled"] = False
    # Every zone counts as due before the next run, whatever the clock says:
    # the write window has its own tests (test_addon_write_rules).
    monkeypatch.setattr(pipeline, "WRITE_MARGIN", pipeline.timedelta(days=2))
    services = []

    def setup(**overrides):
        opts.update(overrides)
        (tmp_path / "options.json").write_text(json.dumps(opts), encoding="utf-8")
        return opts

    states = {"sensor.inverter_battery": "60", "binary_sensor.inverter_grid": "on"}
    for n, at in enumerate(ZONE_TIMES, start=1):
        states[f"number.inverter_program_{n}_soc"] = "30"
        states[f"time.inverter_program_{n}_time"] = at
    states[opts["floor_input_entity"]] = "20"

    attributes: dict[str, dict] = {}

    def ha_get(path, timeout=180):
        if path == "/api/states":
            entities = set(states) | {
                str(opts[k]) for k in pipeline.ENTITY_OPTION_KEYS
                if opts.get(k) and "." in str(opts[k]) and "{n}" not in str(opts[k])
            }
            return [ha_get(f"/api/states/{entity}") for entity in sorted(entities)]
        entity = path.rsplit("/", 1)[-1]
        if entity in states:
            return {
                "entity_id": entity,
                "state": states[entity],
                "attributes": attributes.get(entity, {}),
            }
        return {"entity_id": entity, "state": "1000"}

    def ha_service(domain, service, payload):
        services.append((domain, service, payload))
        if service == "set_value":
            states[payload["entity_id"]] = str(payload["value"])
        elif service in ("turn_on", "turn_off"):
            states[payload["entity_id"]] = service.removeprefix("turn_")
        elif service == "select_option":
            states[payload["entity_id"]] = payload["option"]

    def archive_weather(site):
        # Built around the clock of the run, so a test may freeze it after setup.
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        index = pd.date_range(now - timedelta(hours=48), periods=96, freq="h")
        elevation = np.clip(np.sin((index.hour - 6) / 12 * np.pi), 0, None)
        weather = pd.DataFrame(
            {
                "temperature_2m": 8.0,
                "shortwave_radiation": 700 * elevation,
                "direct_normal_irradiance": 500 * elevation,
                "diffuse_radiation": 120 * elevation,
                "cloud_cover": 20.0,
            },
            index=index,
        )
        return weather, "fake.json", False

    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    monkeypatch.setattr(pipeline, "SHARE", tmp_path / "share")
    monkeypatch.setattr(pipeline.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(pipeline, "ha_get", ha_get)
    monkeypatch.setattr(pipeline, "ha_service", ha_service)
    monkeypatch.setattr(pipeline, "fetch_history", lambda start, end, entities: {})
    monkeypatch.setattr(pipeline, "archive_weather", archive_weather)
    monkeypatch.setattr(pipeline, "fetch_ensemble", lambda site: None)
    setup()
    return {
        "setup": setup,
        "services": services,
        "states": states,
        "attributes": attributes,
        "data": tmp_path,
    }


def test_run_produces_report_and_logs(fake_site):
    report = pipeline.run()
    data = fake_site["data"]
    assert report["advisory"]["optimizer"] is not None
    assert len(report["hourly"]["load_p50_kw"]) == 24
    assert pipeline.data_store.exists(data / "forecast_log.jsonl")
    assert (data / "drift_state.json").exists()
    assert "self_learning" in report["data"]
    assert report["data"]["pv_method"] in {"fallback", "model"}
    assert report["notification"].startswith("Теневой план")
    assert not (data / "share" / "shadow_reports").exists()
    # Shadow mode writes nothing but the notification (plus self-clearing
    # dismissals of the error notifications, which are no-ops here).
    assert {s[:2] for s in fake_site["services"]} == {
        ("persistent_notification", "create"),
        ("persistent_notification", "dismiss"),
    }
    assert not [s for s in fake_site["services"] if s[1] == "create" and "problem" in s[2]["notification_id"]]


def test_report_carries_inverter_set_refresh_only_when_given(fake_site):
    info = {"changed": True, "rebuilt_rows": 3, "excluded_rows": 1}
    assert pipeline.run(inverter_set_refresh=info)["data"]["inverter_set_refresh"] == info
    assert "inverter_set_refresh" not in pipeline.run()["data"]


def test_apply_mode_writes_zone_targets(fake_site):
    fake_site["setup"](apply_mode=True)
    report = pipeline.run()
    writes = [s for s in fake_site["services"] if s[1] == "set_value"]
    assert writes, report["notification"]
    assert not report["advisory"]["apply_errors"]
    # The inverter's SOC floor entity is read only, even when the
    # recommendation differs from it by more than one SOC step.
    floor = report["advisory"]["recommended_floor_soc"]
    assert abs(floor - report["advisory"]["current_floor_soc"]) >= 0.05
    assert not [s for s in fake_site["services"] if s[2].get("entity_id") == "input_number.deye_soc_backup"]


def test_apply_mode_switched_off_mid_run_stops_the_writes(fake_site, monkeypatch):
    fake_site["setup"](apply_mode=True)
    weather = pipeline.archive_weather

    def owner_switches_off(site):
        fake_site["setup"](apply_mode=False)  # saved while the run computes
        return weather(site)

    monkeypatch.setattr(pipeline, "archive_weather", owner_switches_off)
    report = pipeline.run()
    assert not [s for s in fake_site["services"] if s[1] in ("set_value", "turn_on", "turn_off")]
    assert report["apply_mode"] is False
    assert report["summary"].startswith("Теневой план")


def test_shared_full_report_can_restore_the_panel_plan(fake_site, monkeypatch):
    import main
    import storage_migration

    pipeline.run()
    data = fake_site["data"]
    target = pipeline.data_store.json_paths(data / "shadow_reports")[0]
    raw = pipeline.data_store.read_bytes(target)
    source = data / "share" / "shadow_reports" / target.name
    source.parent.mkdir(parents=True)
    source.write_bytes(raw)
    pipeline.data_store.remove(target)
    result = storage_migration.migrate_shared(data, data / "share")
    monkeypatch.setattr(main, "DATA", data)
    assert result["restored"] == 1 and not source.exists()
    assert pipeline.data_store.read_bytes(target) == raw
    assert main.latest_report() == json.loads(raw)


def test_weather_selection_loads_only_matching_models(fake_site, monkeypatch):
    fake_site["setup"](open_meteo_model="icon")
    paths = []

    def missing(path):
        paths.append(path)
        raise FileNotFoundError(path)

    monkeypatch.setattr(pipeline.LoadQuantileBundle, "load", missing)
    monkeypatch.setattr(pipeline.PvQuantileBundle, "load", missing)
    report = pipeline.run()
    expected = fake_site["data"] / "weather_models" / "icon" / "models"
    assert paths == [expected / "load_quantiles_v1", expected / pipeline.PV_MODEL]
    assert report["data"]["weather_model"] == "icon"
    assert report["data"]["models_learning"]
    assert report["data"]["load_method"] == "fallback"
    assert report["data"]["load_fallback_reason"].startswith("FileNotFoundError")


@pytest.mark.parametrize("model", ["auto", "icon"])
def test_missing_weather_models_do_not_calibrate_against_other_sources(fake_site, monkeypatch, model):
    fake_site["setup"](open_meteo_model=model)
    # A missing version is a wildcard in learning.forecast_pairs. It must
    # not let Auto's historical model errors become ICON's first drift state.
    original = pipeline.learning.self_correct

    def correct(log, audit, tz, now, **kwargs):
        starts = pd.date_range(now - timedelta(hours=72), periods=72, freq="h")
        old_audit = pd.DataFrame(
            {"load_kw": 1.0, "load_filter": "keep", "pv_measured_kw": 1.0,
             "pv_filter": "keep", "solar_elevation_deg": 20.0}, index=starts
        )
        log = [pipeline.learning.log_entry(
            starts[n], starts[n:n + 24], ([3.0] * 24, [4.0] * 24, [5.0] * 24), "model",
            ([3.0] * 24, [4.0] * 24, [5.0] * 24), "model",
            versions={"load": "old-auto-model", "pv": "old-auto-model"},
        ) for n in range(0, 72, 24)]
        return original(log, old_audit, tz, now, **kwargs)

    monkeypatch.setattr(pipeline.learning, "self_correct", correct)
    report = pipeline.run()
    learned = report["data"]["self_learning"]
    assert learned["load"]["pairs"] == 0
    assert "pv" not in learned  # PV has no daily correction
    assert learned["drift"]["pv"]["pairs"] == 0
    assert not learned["drift"]["drift"]


def test_forecast_log_keeps_the_corrected_load_band_and_the_raw_training_data(fake_site, monkeypatch):
    fake_site["setup"]()
    monkeypatch.setattr(pipeline.LoadQuantileBundle, "load", lambda path: object())

    def predict(bundle, audit, starts, issue, weather):
        return pd.DataFrame({"load_p10_kw": 0.4, "load_p50_kw": 0.5, "load_p90_kw": 0.6}, index=starts)

    monkeypatch.setattr(pipeline, "forecast_load", predict)
    correction = pipeline.learning.Calibration("load", pairs=100, hourly=[0.3] * 24)
    monkeypatch.setattr(pipeline.learning, "self_correct", lambda *a, **kw: ({"load": correction}, {}))
    pipeline.run()
    entry = pipeline.learning.read_forecast_log(fake_site["data"] / "forecast_log.jsonl")[-1]
    for q, raw in (("p10", 0.4), ("p50", 0.5), ("p90", 0.6)):
        assert entry["load"][q] == [raw] * pipeline.PLAN_HOURS
        assert entry[f"load_{q}_used"] == pytest.approx([raw + 0.3] * pipeline.PLAN_HOURS)


def test_weather_selection_has_separate_calibration_identity(fake_site, monkeypatch):
    opts = fake_site["setup"](open_meteo_model="icon")
    data = fake_site["data"]
    model_dir = data / "weather_models" / "icon" / "models"
    for name in ("load_quantiles_v1", pipeline.PV_MODEL):
        path = model_dir / name
        path.mkdir(parents=True)
        (path / "bundle.json").write_text("{}")

    monkeypatch.setattr(pipeline.LoadQuantileBundle, "load", lambda path: object())

    def load_prediction(bundle, audit, starts, issue, weather):
        return pd.DataFrame(
            {f"load_{q}_kw": value for q, value in (("p10", 0.5), ("p50", 1.0), ("p90", 1.5))},
            index=starts,
        )

    class PvBundle:
        geometry = pipeline.site_pv_geometry(opts)

        def predict(self, frame):
            return pd.DataFrame(
                {f"pv_{q}_kw": value for q, value in (("p10", 0.0), ("p50", 0.1), ("p90", 0.2))},
                index=frame.index,
            )

    monkeypatch.setattr(pipeline, "forecast_load", load_prediction)
    monkeypatch.setattr(pipeline.PvQuantileBundle, "load", lambda path: PvBundle())
    report = pipeline.run()
    log = json.loads(pipeline.data_store.read_text(data / "forecast_log.jsonl").splitlines()[-1])
    for target in ("load", "pv"):
        assert log[target]["method"] == "model"
        assert log[target]["version"].startswith("icon:")
    assert report["data"]["weather_model"] == "icon"
    assert (data / "weather_models" / "icon" / "drift_state.json").exists()
    assert not (data / "drift_state.json").exists()


LEARNED = {
    "identified_utc": "2026-11-20T00:00:00+00:00",
    "battery": {
        "status": "ok",
        "capacity_kwh": 28.0,
        "round_trip_efficiency": 0.9,
        "eta_one_way": 0.95,
    },
    "limits": {"max_charge_kw": 4.0, "max_discharge_kw": 4.0},
    "pv_geometry": None,
    "critical_profile_kw": [0.3] * 18 + [1.5] * 6,
}


def test_autotune_applies_learned_hardware(fake_site):
    (fake_site["data"] / "hardware.json").write_text(json.dumps(LEARNED), encoding="utf-8")
    fake_site["setup"](autotune=True)
    report = pipeline.run()
    assert report["data"]["battery_soh_source"] == "identified"
    assert any("ёмкость" in note for note in report["data"]["hardware"]["applied"])
    assert "Железо по данным" in report["notification"]


def test_learned_hardware_is_advice_only_without_autotune(fake_site):
    (fake_site["data"] / "hardware.json").write_text(json.dumps(LEARNED), encoding="utf-8")
    report = pipeline.run()
    assert report["data"]["battery_soh_source"] == "default"
    assert report["data"]["hardware"]["applied"] == []
    assert "только совет" in report["notification"]


def test_priority_flexible_loads_and_sensors(fake_site, monkeypatch):
    posted = {}
    monkeypatch.setattr(
        pipeline, "ha_post_state", lambda entity, state, attrs: posted.update({entity: state})
    )
    fake_site["setup"](
        priority_mode="resilience",
        publish_sensors=True,
        deferrable_loads=[{"name": "Boiler", "power_kw": 2.0, "hours": 2}],
    )
    report = pipeline.run()
    assert report["data"]["priority_mode"] == "resilience"
    assert report["data"]["reserve_margin_hours"] == 0.0  # quiet: no margin
    (item,) = report["advisory"]["deferrable"]
    assert item["start_local"] is not None
    assert "Boiler" in report["notification"]
    assert "Автономия сейчас" in report["notification"]
    assert set(posted) == {
        "sensor.emhass_shadow_floor_soc",
        "sensor.emhass_shadow_autonomy_hours",
        "binary_sensor.emhass_shadow_save_battery",
        "sensor.emhass_shadow_outage_remaining_hours",
        "sensor.emhass_shadow_outage_stats",
        "sensor.emhass_shadow_boiler_start",
        "sensor.emhass_shadow_pv_forecast",
        "sensor.emhass_shadow_pv_forecast_p10",
        "sensor.emhass_shadow_load_forecast",
        "sensor.emhass_shadow_pv_forecast_day_ahead",
        "sensor.emhass_shadow_load_forecast_day_ahead",
        "sensor.emhass_shadow_weather_irradiance",
        "sensor.emhass_shadow_weather_cloud_cover",
        "sensor.emhass_shadow_weather_temperature",
    }
    # This hour's forecast in W; the day-old one is unknown on a first run.
    assert posted["sensor.emhass_shadow_load_forecast"] == round(
        report["hourly"]["load_p50_kw"][0] * 1000
    )
    assert posted["sensor.emhass_shadow_load_forecast_day_ahead"] == "unknown"
    assert report["data"]["published_sensors"] == sorted(posted, key=list(posted).index)


def test_apply_mode_drives_grid_charge_flags(fake_site):
    states = fake_site["states"]
    for n in range(1, 7):
        states[f"switch.inverter_program_{n}_charging"] = "on"
    fake_site["setup"](
        apply_mode=True,
        tariff_enabled=True,
        tariff_cheap_windows="23:00-07:00",
        tou_grid_charge_entity_template="switch.inverter_program_{n}_charging",
    )
    report = pipeline.run()
    plan = {item["n"]: item for item in report["advisory"]["grid_charge"]}
    assert plan[1]["desired"] and plan[1]["reason"] == "дешёвый тариф"  # 00:00-06:00
    off = {s[2]["entity_id"] for s in fake_site["services"] if s[:2] == ("switch", "turn_off")}
    # 10:00 and 14:00 zones: expensive hours, the small cold-start reserve is met.
    assert {"switch.inverter_program_3_charging", "switch.inverter_program_4_charging"} <= off
    assert "switch.inverter_program_1_charging" not in off
    assert any(
        line.startswith("заряд из сети зона 3: off") for line in report["advisory"]["applied"]
    )


def test_shadow_mode_reports_grid_charge_advice_without_writing(fake_site):
    fake_site["setup"](tou_grid_charge_entity_template="switch.inverter_program_{n}_charging")
    report = pipeline.run()
    assert len(report["advisory"]["grid_charge"]) == 6
    assert not [s for s in fake_site["services"] if s[0] == "switch"]


def test_ignored_writes_are_not_reported_as_applied(fake_site, monkeypatch):
    """Review case: the device keeps every value; nothing may count as applied."""
    for n in range(1, 7):
        fake_site["states"][f"switch.inverter_program_{n}_charging"] = "on"
    fake_site["setup"](
        apply_mode=True,
        tariff_enabled=True,
        tariff_cheap_windows="23:00-07:00",
        tou_grid_charge_entity_template="switch.inverter_program_{n}_charging",
    )
    monkeypatch.setattr(pipeline, "ha_service", lambda *a: None)  # accepted, not applied
    report = pipeline.run()
    assert report["advisory"]["applied"] == []
    errors = report["advisory"]["apply_errors"]
    assert errors and all("не подтверждена" in e for e in errors)
    assert any(e.startswith("заряд из сети") for e in errors)


def test_readback_tolerance_is_below_half_a_step(fake_site):
    states = fake_site["states"]
    states["number.x"] = "30"
    assert not pipeline.readback_ok("number.x", 35.0, 5)
    states["number.x"] = "34"
    assert pipeline.readback_ok("number.x", 35.0, 5)
    states["switch.y"] = "on"
    assert pipeline.readback_ok("switch.y", "on", 5)
    assert not pipeline.readback_ok("switch.y", "off", 5)


def _write_outages(data, ends_days_ago, hours=3.0):
    now = datetime.now(UTC)
    lines = []
    for days in ends_days_ago:
        end = now - timedelta(days=days)
        start = end - timedelta(hours=hours)
        lines.append(
            json.dumps(
                {
                    "start_utc": start.isoformat(),
                    "end_record_utc": end.isoformat(),
                    "interrupted": False,
                }
            )
        )
    (data / "outages.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_quiet_period_holds_no_outage_reserve(fake_site):
    _write_outages(fake_site["data"], [30, 25, 21])  # a series that ended weeks ago
    report = pipeline.run()
    assert not report["reserve"]["regime"]["active"]
    assert report["reserve"]["reserve_kwh"] == 0.0
    assert report["advisory"]["recommended_floor_soc"] == pytest.approx(0.10)  # min SOC
    assert report["outage_risk"] is None  # old outages leave no risk hours behind
    assert "резерв под отключения не держим" in report["notification"]


def test_live_series_holds_a_reserve_with_margin(fake_site):
    # recommended_floor_soc is the floor of the current hour, and on a sunny
    # morning PV covers the critical load: the reserve then needs no battery
    # and the floor drops to min SOC. Pin the clock off those hours.
    with fixture_clock():
        _write_outages(fake_site["data"], [9, 6, 3, 1], hours=4.0)
        fake_site["setup"](priority_mode="resilience")
        report = pipeline.run()
    regime = report["reserve"]["regime"]
    assert regime["active"] and regime["events_in_window"] == 4
    assert report["reserve"]["duration_hours"] == pytest.approx(4.0, abs=0.01)
    assert report["reserve"]["margin_hours"] == 1.0  # resilience default
    assert report["advisory"]["recommended_floor_soc"] > 0.10
    assert "Серия отключений идёт" in report["notification"]


def test_floor_is_never_the_overnight_deficit(fake_site):
    # Winter-like: tiny PV, a whole night ahead; no series -> floor = min SOC.
    report = pipeline.run()
    assert max(step["floor_soc"] for step in report["advisory"]["floor_profile"]) == pytest.approx(
        0.10
    )
    assert not report["advisory"]["optimizer"]["floor_relaxed"]
    assert "не помещается" not in report["notification"]


DEYE_OPTIONS = ["Disabled", "Grid", "Gen", "Grid & Gen"]


def test_apply_mode_drives_deye_select_flags(fake_site):
    for n in range(1, 7):
        entity = f"select.inverter_program_{n}_charging"
        fake_site["states"][entity] = "Grid"
        fake_site["attributes"][entity] = {"options": DEYE_OPTIONS}
    fake_site["states"]["select.inverter_program_6_charging"] = "Grid & Gen"
    fake_site["setup"](
        apply_mode=True,
        tariff_enabled=True,
        tariff_cheap_windows="23:00-07:00",
        tou_grid_charge_entity_template="select.inverter_program_{n}_charging",
    )
    # Fixed clock: 15:00 Europe/Istanbul. From 23:00 the 22:00 zone in effect
    # lies wholly in the cheap window and rightly turns grid charging on.
    with fixture_clock():
        report = pipeline.run()
    plan = {item["n"]: item for item in report["advisory"]["grid_charge"]}
    assert plan[1]["target_state"] == "Grid"  # 00:00-06:00, cheap
    assert plan[3]["target_state"] == "Disabled"  # 10:00, expensive
    assert plan[6]["target_state"] == "Gen"  # 22:00 keeps its generator charging
    selects = [s for s in fake_site["services"] if s[:2] == ("select", "select_option")]
    assert {s[2]["option"] for s in selects} <= {"Disabled", "Gen"}
    assert not report["advisory"]["apply_errors"]
    assert fake_site["states"]["select.inverter_program_3_charging"] == "Disabled"


def test_select_without_a_matching_option_is_reported(fake_site):
    for n in range(1, 7):
        entity = f"select.inverter_program_{n}_charging"
        fake_site["states"][entity] = "Mode A"
        fake_site["attributes"][entity] = {"options": ["Mode A", "Mode B"]}
    fake_site["setup"](
        apply_mode=True, tou_grid_charge_entity_template="select.inverter_program_{n}_charging"
    )
    report = pipeline.run()
    assert any("нет подходящего варианта" in e for e in report["advisory"]["apply_errors"])


def test_routine_replans_stay_quiet_unless_they_write(fake_site):
    report = pipeline.run(notify="changes")  # shadow mode: nothing written
    assert report["advisory"]["applied"] == []
    # No plan summary and no error notifications raised on a healthy quiet run;
    # only self-clearing dismissals are allowed.
    assert not [s for s in fake_site["services"] if s[:2] == ("persistent_notification", "create")]
    fake_site["setup"](apply_mode=True)
    pipeline.run(notify="changes")
    assert [s for s in fake_site["services"] if s[:2] == ("persistent_notification", "create")]


def test_stale_weather_raises_and_clears_error_notification(fake_site, monkeypatch):
    def no_weather(site):
        raise OSError("no route to open-meteo")

    monkeypatch.setattr(pipeline, "archive_weather", no_weather)
    report = pipeline.run(notify="changes")  # quiet replan still reports the problem
    assert report["pv_forecast_kwh_24h"] is None
    assert not any(report["hourly"]["pv_p50_kw"])
    entry = pipeline.learning.read_forecast_log(fake_site["data"] / "forecast_log.jsonl")[-1]
    assert entry["pv_available"] is False
    creates = [s for s in fake_site["services"] if s[:2] == ("persistent_notification", "create")]
    weather = [s for s in creates if s[2]["notification_id"] == "emhass_shadow_problem_weather"]
    assert weather and "Open-Meteo" in weather[0][2]["message"]

    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    index = pd.date_range(now - timedelta(hours=48), periods=96, freq="h")
    elevation = np.clip(np.sin((index.hour - 6) / 12 * np.pi), 0, None)
    fresh = pd.DataFrame(
        {
            "temperature_2m": 8.0,
            "shortwave_radiation": 700 * elevation,
            "direct_normal_irradiance": 500 * elevation,
            "diffuse_radiation": 120 * elevation,
            "cloud_cover": 20.0,
        },
        index=index,
    )
    monkeypatch.setattr(pipeline, "archive_weather", lambda site: (fresh, "fresh.json", False))
    fake_site["services"].clear()
    pipeline.run(notify="changes")
    dismissals = [s for s in fake_site["services"] if s[:2] == ("persistent_notification", "dismiss")]
    assert any(s[2]["notification_id"] == "emhass_shadow_problem_weather" for s in dismissals)
    assert not [
        s for s in fake_site["services"]
        if s[:2] == ("persistent_notification", "create") and "problem" in s[2]["notification_id"]
    ]


def test_bms_calibration_charges_the_night_zone_to_full(fake_site):
    for n in range(1, 7):
        entity = f"select.inverter_program_{n}_charging"
        fake_site["states"][entity] = "Disabled"
        fake_site["attributes"][entity] = {"options": ["Disabled", "Grid", "Generator", "Both"]}
    fake_site["setup"](
        apply_mode=True,
        calibration_charge_enabled=True,
        tou_grid_charge_entity_template="select.inverter_program_{n}_charging",
    )
    # Fixed clock: 15:00 Europe/Istanbul, the whole night window ahead. Between
    # 06:00 and 07:00 only its last hour is left, in zone 2, too short for 100 %.
    with fixture_clock():
        report = pipeline.run()
    calib = report["data"]["calibration"]
    assert calib["due"] and calib["days_since_full"] is None  # no full charge in history
    assert 1 in calib["zones"]  # 00:00-06:00 covers the default night window
    zone1 = next(t for t in report["advisory"]["optimizer"]["zone_targets"] if t["n"] == 1)
    assert zone1["optimal_soc_pct"] == 100
    plan = {item["n"]: item for item in report["advisory"]["grid_charge"]}
    assert plan[1]["desired"] and plan[1]["reason"].startswith("калибровка BMS")
    assert fake_site["states"]["select.inverter_program_1_charging"] == "Grid"
    assert fake_site["states"]["number.inverter_program_1_soc"] == "100"
    assert "Калибровка BMS" in report["notification"]


def test_a_full_battery_resets_the_calibration(fake_site):
    fake_site["states"]["sensor.inverter_battery"] = "100"
    fake_site["setup"](calibration_charge_enabled=True)
    report = pipeline.run()
    calib = report["data"]["calibration"]
    assert not calib["due"] and calib["days_since_full"] == 0.0
    assert "Калибровка BMS" not in report["notification"]


def test_calibration_switched_off(fake_site):
    report = pipeline.run()
    assert not report["data"]["calibration"]["due"]


def test_outage_in_progress_is_reported(fake_site, monkeypatch):
    from emhass.outage_log import OutageEvent

    now = datetime.now(UTC)
    events = [
        OutageEvent(now - timedelta(days=d, hours=3), now - timedelta(days=d), "measured", False)
        for d in (1, 2, 3, 4)
    ]
    events.append(OutageEvent(now - timedelta(hours=1), None, "measured", False))
    monkeypatch.setattr(pipeline, "load_outage_events", lambda: events)
    report = pipeline.run()
    outage = report["advisory"]["outage_now"]
    assert outage["elapsed_h"] == pytest.approx(1.0, abs=0.05)
    assert outage["remaining_typical_h"] == pytest.approx(2.0, abs=0.05)
    assert "Сеть отключена 1.0 ч" in report["notification"]


def test_notification_is_the_short_summary_and_the_full_report_stays(fake_site):
    fake_site["setup"](apply_mode=True, tariff_enabled=True)
    report = pipeline.run()
    summary = report["summary"].splitlines()
    assert summary[0].startswith("План батареи на") and "записан в инвертор" in summary[0]
    assert any(line.startswith("• Сегодня до полуночи: дом ≈") for line in summary)
    assert any(line.startswith("• Завтра: дом ≈") for line in summary)
    assert any(line.startswith("• Батарея сейчас ") for line in summary)
    assert any(line.startswith("• Записал: ") for line in summary)
    assert len(summary) < len(report["notification"].splitlines())
    # Detail lines live only in the full report.
    assert "P90" in report["notification"] and "P90" not in report["summary"]
    sent = [s[2] for s in fake_site["services"] if s[:2] == ("persistent_notification", "create")
            and s[2]["notification_id"] == "emhass_shadow_plan"]
    assert [s["message"] for s in sent] == [report["summary"]]


def test_compact_zones_groups_neighbours_with_one_target():
    assert pipeline.compact_zones([(3, 10), (1, 20), (2, 10), (5, 10), (6, 10)]) == (
        "зона 1 → 20%, зоны 2–3 → 10%, зоны 5–6 → 10%"
    )
    assert pipeline.compact_zones([]) == ""
    starts = {1: "00:00", 2: "06:00:00", 3: "10:00", 4: "16:00", 5: "20:00", 6: "22:00"}
    assert pipeline.compact_zones([(6, 30), (1, 30), (2, 10), (3, 10)], starts) == (
        "00:00–06:00 → 30%, 06:00–16:00 → 10%, 22:00–00:00 → 30%"
    )


def test_summary_lines_say_what_they_mean():
    lines = pipeline.forecast_lines({"today": {"load": 2.5, "pv": 0.0},
                                     "tomorrow": {"load": 14.5, "pv": 2.0}})
    assert lines == [
        "• Сегодня до полуночи: дом ≈2,5 кВт·ч, солнце ≈0 кВт·ч — не хватит ≈2,5 кВт·ч, возьмём из батареи и сети",
        "• Завтра: дом ≈14,5 кВт·ч, солнце ≈2 кВт·ч — не хватит ≈12,5 кВт·ч, возьмём из батареи и сети",
    ]
    assert pipeline.forecast_lines({"today": {"load": 3.0, "pv": 9.0},
                                    "tomorrow": {"load": 1.0, "pv": None}}) == [
        "• Сегодня до полуночи: дом ≈3 кВт·ч, солнце ≈9 кВт·ч — излишек солнца ≈6 кВт·ч",
        "• Завтра: дом ≈1 кВт·ч, прогноза солнца нет",
    ]
    assert pipeline.savings_line(17.5, True) == "• Батарея сэкономит за 24 ч ≈17,5 (в ценах вашего тарифа)"
    assert pipeline.savings_line(4.2, False) == "• Батарея сэкономит за 24 ч ≈4,2 кВт·ч покупки из сети"
    assert pipeline.savings_line(-0.3, True) == "• Батарея за ближайшие 24 ч почти ничего не сэкономит"


def test_calendar_day_totals_follow_local_days_across_dst():
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Europe/Berlin")
    # 22:00 local on the day before the autumn change: today has 2 hours left,
    # tomorrow (2026-10-25) has 25 hours.
    starts = pd.date_range("2026-10-24T20:00:00Z", periods=48, freq="h")
    totals = pipeline.calendar_day_totals(starts, tz, [1.0] * 48, None)
    assert totals == {"today": {"load": 2.0, "pv": None}, "tomorrow": {"load": 25.0, "pv": None}}


def test_fallback_pv_optimistic_scenario_never_below_the_median():
    starts = pd.date_range("2026-06-21T06:00:00Z", periods=12, freq="h")
    opts = {"latitude": 52.5, "longitude": 13.4, "panel_tilt_deg": 30,
            "panel_azimuth_deg": 180, "panel_kwp": 10}
    weather = pd.DataFrame({"cloud_cover": [0.0] * 14},
                           index=pd.date_range(starts[0], periods=14, freq="h"))
    p10, p50, p90 = pipeline._fallback_pv_forecast(starts, opts, weather)
    assert max(p50) > 5
    assert all(a <= b <= c for a, b, c in zip(p10, p50, p90, strict=True))


def _zone_writes(fake_site):
    return [s for s in fake_site["services"] if s[1] == "set_value"]


def _reset_zones(fake_site, value):
    for n in range(1, len(ZONE_TIMES) + 1):
        fake_site["states"][f"number.inverter_program_{n}_soc"] = value
    fake_site["services"].clear()


def test_every_run_writes_the_zones_that_changed(fake_site):
    """No write interval: a zone moved off the plan is written by the next run."""
    fake_site["setup"](apply_mode=True)
    pipeline.run()
    assert _zone_writes(fake_site)
    _reset_zones(fake_site, "30")  # the plan wants the same changes again
    report = pipeline.run()
    assert _zone_writes(fake_site)
    assert report["apply_deferred"]["count"] == 0
    assert report["summary"].splitlines()[0].endswith("записан в инвертор")


def test_outage_reserve_is_lifted_by_the_next_run(fake_site):
    fake_site["setup"](apply_mode=True)
    pipeline.run()  # quiet period: no reserve
    _write_outages(fake_site["data"], [9, 6, 3, 1], hours=4.0)
    fake_site["setup"](apply_mode=True, priority_mode="resilience")
    _reset_zones(fake_site, "10")  # every zone at min SOC, below the new reserve
    report = pipeline.run()
    writes = _zone_writes(fake_site)
    assert writes, report["notification"]
    assert all(float(s[2]["value"]) > 10 for s in writes)


def test_unavailable_zones_plan_from_last_report_and_write_nothing(fake_site):
    fake_site["setup"](apply_mode=True)
    pipeline.run()  # leaves a report with the zone layout
    fake_site["services"].clear()
    for n in range(1, 7):
        fake_site["states"][f"time.inverter_program_{n}_time"] = "unavailable"
        fake_site["states"][f"number.inverter_program_{n}_soc"] = "unavailable"

    report = pipeline.run()  # used to raise ValueError on float("unavailable")

    assert not [s for s in fake_site["services"] if s[1] in ("set_value", "select_option")]
    assert report["data"]["inverter_state_fallback"]
    assert any("запись пропущена" in e for e in report["advisory"]["apply_errors"])
    assert "в инвертор ничего не записано" in report["summary"]
    assert all(p["from"] != "unavailable" for p in report["advisory"]["programs"])


def test_unavailable_soc_uses_recent_audit_value(fake_site, monkeypatch):
    issue = pd.Timestamp("2026-12-07 10:00", tz="UTC")
    audit = pd.DataFrame({"soc_mean": [0.40, 0.55]}, index=[issue - pd.Timedelta(hours=2), issue - pd.Timedelta(hours=1)])
    fake_site["states"]["sensor.inverter_battery"] = "unavailable"
    ent = pipeline.resolve_entities(pipeline.options())
    soc, programs, notes = pipeline.inverter_state(ent, audit, issue.to_pydatetime())
    assert soc == "55" and len(programs) == 6 and notes
    stale = audit.set_axis(audit.index - pd.Timedelta(hours=5))
    with pytest.raises(RuntimeError, match="SOC"):
        pipeline.inverter_state(ent, stale, issue.to_pydatetime())


def test_optimizer_and_self_correction_failures_are_reported(fake_site, monkeypatch):
    def boom(*args, **kwargs):
        raise ZeroDivisionError("division by zero")

    monkeypatch.setattr(pipeline.optimize, "run_plan", boom)
    monkeypatch.setattr(pipeline.learning, "self_correct", boom)
    report = pipeline.run()
    assert report["advisory"]["optimizer"] is None
    limits = report["data"]["battery_limits"]
    assert limits["min_soc_pct"] == 10
    assert limits["capacity_kwh"] == pytest.approx(pipeline.options()["capacity_kwh"] * report["reserve"]["soh"])
    assert report["data"]["optimizer_error"].startswith("ZeroDivisionError")
    assert report["data"]["self_learning_error"].startswith("ZeroDivisionError")
    assert "Оптимизатор завершился ошибкой" in report["summary"]
    assert "Самокоррекция прогнозов не сработала" in report["summary"]


def test_master_zone_template_without_a_zone_number_writes_nothing(fake_site):
    """Saved in the Supervisor tab (no panel check): all zones would share one entity."""
    fake_site["setup"](apply_mode=True, tou_soc_entity_template="number.inverter_program_1_soc")
    ent = pipeline.resolve_entities(pipeline.options())
    assert ent["tou_soc"] == [] and ent["tou_time"] == []
    assert ent["inverters"][0]["tou_soc"] == []
    report = pipeline.run()
    assert not _zone_writes(fake_site)
    assert any("запись пропущена" in e for e in report["advisory"]["apply_errors"])
    fake_site["setup"](tou_soc_entity_template="number.inverter_program_{zone}_soc")
    assert pipeline.resolve_entities(pipeline.options())["tou_soc"] == []


def test_an_unconfirmed_write_is_sent_again(fake_site, monkeypatch):
    fake_site["setup"](apply_mode=True)
    working = pipeline.ha_service
    monkeypatch.setattr(pipeline, "ha_service", lambda *a: None)  # accepted, not applied
    report = pipeline.run()
    assert report["advisory"]["apply_errors"] and report["advisory"]["applied"] == []
    for field in ("summary", "notification"):
        assert "запись не подтверждена" in report[field].splitlines()[0]
    monkeypatch.setattr(pipeline, "ha_service", working)
    report = pipeline.run()
    assert _zone_writes(fake_site) and report["apply_deferred"]["count"] == 0


def test_failed_optimizer_never_lowers_zones(fake_site, monkeypatch):
    fake_site["setup"](apply_mode=True)
    _reset_zones(fake_site, "80")  # e.g. the night charge target of the last good plan
    fake_site["states"]["number.inverter_program_3_soc"] = "5"  # below min SOC: a raise

    def boom(*args, **kwargs):
        raise ZeroDivisionError("division by zero")

    run_plan = pipeline.optimize.run_plan
    monkeypatch.setattr(pipeline.optimize, "run_plan", boom)
    report = pipeline.run()
    writes = {s[2]["entity_id"]: float(s[2]["value"]) for s in _zone_writes(fake_site)}
    assert list(writes) == ["number.inverter_program_3_soc"] and writes["number.inverter_program_3_soc"] > 5
    assert report["apply_deferred"]["count"] == 5
    assert "когда оптимизатор снова рассчитает план" in report["summary"]
    monkeypatch.setattr(pipeline.optimize, "run_plan", run_plan)
    fake_site["services"].clear()
    pipeline.run()  # the good plan may lower
    assert any(float(s[2]["value"]) < 80 for s in _zone_writes(fake_site))


def test_unreadable_grid_charge_flag_blocks_every_write(fake_site):
    for n in range(1, 7):
        fake_site["states"][f"switch.inverter_program_{n}_charging"] = "off"
    fake_site["states"]["switch.inverter_program_3_charging"] = "unavailable"
    fake_site["setup"](
        apply_mode=True, tou_grid_charge_entity_template="switch.inverter_program_{n}_charging"
    )
    report = pipeline.run()
    assert not [s for s in fake_site["services"] if s[1] in ("set_value", "turn_on", "turn_off")]
    errors = report["advisory"]["apply_errors"]
    assert any("запись пропущена" in e and "зона 3" in e for e in errors)


def _one_zone(fake_site, soc_pct):
    fake_site["setup"](tou_grid_charge_entity_template="switch.inverter_program_{n}_charging")
    ent = pipeline.resolve_entities(pipeline.options())
    return ent, {0: [{"n": 1, "from": "00:00", "soc_pct": soc_pct}]}


def _flag(current, desired=True):
    return {
        "n": 1, "desired": desired, "for_reserve": True, "reason": "резерв",
        "entity": "switch.inverter_program_1_charging", "current": current,
        "target_state": "on" if desired else "off",
    }


def test_zone_is_lowered_with_the_flag_that_makes_it_a_charge_target(fake_site):
    """Throttled: the reserve flag goes on at once; a stale 80 % must not stay next to it."""
    ent, programs = _one_zone(fake_site, 80.0)
    opts = pipeline.options()
    items, deferred = pipeline.write_targets(ent, programs, {1: 40}, [_flag("off")], 5, opts, {1: 40})
    assert [(i["label"], i["expected"]) for i in items] == [("заряд из сети, зона 1", "on"), ("зона 1", 40.0)]
    assert deferred == 0
    # The flag is already on, nothing switches it: the lowering waits as before.
    items, deferred = pipeline.write_targets(ent, programs, {1: 40}, [_flag("on")], 5, opts, {1: 40})
    assert items == [] and deferred == 1


def test_a_raise_of_under_one_step_is_written_and_a_lowering_is_not(fake_site):
    ent, _ = _one_zone(fake_site, 0)
    opts = pipeline.options()

    def write(soc_pct, target):
        programs = {0: [{"n": 1, "from": "00:00", "soc_pct": soc_pct}]}
        items, _ = pipeline.write_targets(ent, programs, {1: target}, [], 5, opts)
        return [(i["expected"], i["step"]) for i in items]

    assert write(37.0, 40) == [(40.0, 3.0)]  # set by hand, below the reserve
    assert write(43.0, 40) == []  # rounding noise downwards: no churn
    assert write(40.0, 40) == []
    # An ignored raise of 2 pp is not within the read-back tolerance.
    fake_site["states"]["number.inverter_program_1_soc"] = "38"
    item = {
        "prefix": "", "label": "зона 1", "entity": "number.inverter_program_1_soc",
        "service": ("number", "noop", {}), "expected": 40.0, "step": 2.0,
    }
    confirmed, errors = pipeline.execute_writes([item], 5)
    assert confirmed == [] and errors == ["зона 1 (запись не подтверждена)"]


def test_apply_mode_switched_off_in_the_supervisor_tab_is_seen(fake_site, monkeypatch):
    opts = fake_site["setup"](apply_mode=True)
    assert pipeline._apply_mode_still_on()
    monkeypatch.setattr(pipeline, "supervisor_options", lambda: {**opts, "apply_mode": False})
    assert not pipeline._apply_mode_still_on()


def test_a_zone_the_device_ignored_is_sent_again(fake_site, monkeypatch):
    """The next run sends only the zone the device ignored."""
    fake_site["setup"](apply_mode=True)
    _reset_zones(fake_site, "80")
    working, dropped = pipeline.ha_service, []

    def service(domain, name, payload):
        if name == "set_value" and (not dropped or dropped[0] == payload["entity_id"]):
            dropped[:] = [payload["entity_id"]]
            return None  # accepted by HA, ignored by the device
        return working(domain, name, payload)

    monkeypatch.setattr(pipeline, "ha_service", service)
    report = pipeline.run()
    assert any("запись не подтверждена" in e for e in report["advisory"]["apply_errors"])
    monkeypatch.setattr(pipeline, "ha_service", working)
    fake_site["services"].clear()
    pipeline.run()
    assert [s[2]["entity_id"] for s in _zone_writes(fake_site)] == dropped


def test_the_charge_flag_waits_for_its_zone_to_be_lowered(fake_site):
    """Flag on over a stale 80 % is a grid charge to 80 %: the lowering goes
    first, and a lowering the device ignored keeps the flag off."""
    ent, programs = _one_zone(fake_site, 80.0)
    opts = pipeline.options()
    zone, flag = "number.inverter_program_1_soc", "switch.inverter_program_1_charging"
    fake_site["states"].update({zone: "80", flag: "off"})

    def items():
        return pipeline.write_targets(ent, programs, {1: 40}, [_flag("off")], 5, opts)[0]

    confirmed, errors = pipeline.execute_writes(items(), 5, pause_s=0)
    assert [s[2]["entity_id"] for s in fake_site["services"][-2:]] == [zone, flag]
    assert len(confirmed) == 2 and errors == []
    assert (fake_site["states"][zone], fake_site["states"][flag]) == ("40", "on")

    fake_site["states"].update({zone: "80", flag: "off"})
    ignored = items()
    ignored[1]["service"] = ("number", "noop", {})  # the device drops the lowering
    confirmed, errors = pipeline.execute_writes(ignored, 5, pause_s=0)
    assert confirmed == [] and fake_site["states"][flag] == "off"
    assert errors == [
        "зона 1 (запись не подтверждена)",
        "заряд из сети, зона 1 (не включён: цель зоны не понижена)",
    ]
    # A raise needs no order: the flag does not wait for it.
    raised = pipeline.write_targets(ent, programs, {1: 90}, [_flag("off")], 5, opts)[0]
    assert all("needs" not in item for item in raised)


def test_a_stand_in_plan_does_not_lower_a_zone(fake_site):
    """Upwards only while the optimizer has no plan: the higher value may be
    the last good night target."""
    ent, programs = _one_zone(fake_site, 80.0)
    opts = pipeline.options()

    def write(target, **kwargs):
        return pipeline.write_targets(ent, programs, {1: target}, [], 5, opts, **kwargs)

    assert write(20, raise_only=True) == ([], 1)
    assert [i["expected"] for i in write(90, raise_only=True)[0]] == [90.0]
    assert [i["expected"] for i in write(20)[0]] == [20.0]  # a real plan lowers


def test_calibration_waits_when_no_zone_lies_inside_the_night_window(fake_site):
    """The plan was asked for 100 % and the report promised it, though no zone
    could carry the charge."""
    for n, at in enumerate(["09:00:00", "10:00:00", "12:00:00", "14:00:00", "18:00:00", "21:00:00"], 1):
        fake_site["states"][f"time.inverter_program_{n}_time"] = at
    fake_site["setup"](apply_mode=True, calibration_charge_enabled=True)
    with fixture_clock():
        report = pipeline.run()
    calib = report["data"]["calibration"]
    assert calib["due"] and calib["no_zone"] and "window_local" not in calib
    assert "Калибровка батареи отложена" in report["summary"]
    assert all(t["optimal_soc_pct"] < 100 for t in report["advisory"]["optimizer"]["zone_targets"])


def test_a_grid_charge_template_that_names_no_zone_blocks_the_write(fake_site):
    """It silently switched the flags off while charge targets were still written."""
    fake_site["setup"](apply_mode=True, tou_grid_charge_entity_template="switch.inverter_charging")
    _reset_zones(fake_site, "80")
    report = pipeline.run()
    assert _zone_writes(fake_site) == []
    assert any("шаблон флагов заряда из сети неверен" in e for e in report["advisory"]["apply_errors"])


def test_zone_bounds_follow_the_inverter_step(fake_site):
    """Max SOC 97 % on a 5 % step: 97 reads back as 95 and was sent again every run."""
    for n in range(1, 7):
        entity = f"select.inverter_program_{n}_charging"
        fake_site["states"][entity] = "Disabled"
        fake_site["attributes"][entity] = {"options": ["Disabled", "Grid", "Generator", "Both"]}
    fake_site["setup"](
        apply_mode=True, calibration_charge_enabled=True, tou_soc_step_pct=5, max_soc_pct=97,
        tou_grid_charge_entity_template="select.inverter_program_{n}_charging",
    )
    with fixture_clock():
        pipeline.run()  # the calibration asks zone 1 for the full 97 %
    assert fake_site["states"]["number.inverter_program_1_soc"] == "95"


def test_a_day_without_an_optimizer_plan_ends_the_raise_only_rule(fake_site, monkeypatch):
    fake_site["setup"](apply_mode=True)
    _reset_zones(fake_site, "80")

    def boom(*args, **kwargs):
        raise ZeroDivisionError("division by zero")

    monkeypatch.setattr(pipeline.optimize, "run_plan", boom)
    pipeline.run()
    assert _zone_writes(fake_site) == []
    since = datetime.now(UTC) - timedelta(hours=pipeline.STAND_IN_MAX_HOURS + 1)
    pipeline.data_store.write_json(
        fake_site["data"] / pipeline.STAND_IN_STATE, {"since_utc": since.isoformat()}
    )
    pipeline.run()  # still no plan: the stand-in targets are written like one
    assert any(float(s[2]["value"]) < 80 for s in _zone_writes(fake_site))


def test_fallback_uses_irradiance_without_increasing_daily_energy_or_night_output():
    starts = pd.date_range("2026-06-21", periods=48, freq="h", tz="UTC")
    opts = {"latitude": 52.5, "longitude": 13.4, "time_zone": "Europe/Berlin",
                "panel_tilt_deg": 30, "panel_azimuth_deg": 180, "panel_kwp": 10}
    w = pd.DataFrame({"cloud_cover": 50.}, index=pd.date_range(starts[0], periods=49, freq="h"))
    old = pipeline._fallback_pv_forecast(starts, opts, w)
    w = w.assign(shortwave_radiation=0., direct_normal_irradiance=0., diffuse_radiation=0.)
    w.iloc[24:, 1:] = 900.
    low, mid, high = pipeline._fallback_pv_forecast(starts, opts, w)
    assert 0 < mid[11] < old[1][11]
    assert sum(mid[24:46]) <= sum(old[1][24:46]) + 1e-8
    for i, original in enumerate(old[1]):
        assert 0 <= low[i] <= mid[i] <= high[i] <= 10
        if not original:
            assert high[i] == 0
    w["shortwave_radiation"] = float("nan")
    assert pipeline._fallback_pv_forecast(starts, opts, w) == old
