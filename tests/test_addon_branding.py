"""A display-name change must remain an update of the existing HA installation."""

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
ADDON = ROOT / "addon_emhass_shadow"
sys.path[:0] = [str(ADDON / "app"), str(ADDON / "src")]
import pipeline  # noqa: E402


def test_solar_reserve_keeps_the_installation_identity():
    config = yaml.safe_load((ADDON / "config.yaml").read_text())
    repository = yaml.safe_load((ROOT / "repository.yaml").read_text())
    assert config["name"].startswith("Solar Reserve")
    assert config["panel_title"] == "Solar Reserve"
    assert config["slug"] == "emhass_shadow"
    assert config["ingress_port"] == 8099
    assert len(config["schema"]) == 75
    assert config["schema"]["backup_layout"] == "list(auto|whole|partial|flexible)?"
    assert config["schema"]["ct_power_pairs"] == "str?"
    load = config["schema"]["deferrable_loads"][0]
    assert load["mode"] == "list(recommend|observe|surplus|schedule)?"
    assert all(load[key].endswith("?") for key in ("entity", "min_soc", "battery_kwh", "delay_s", "cooldown_s"))
    assert config["schema"]["panel_tilt_schedule"] == "str?"
    for key in ("extra_pv_arrays", "pv_history"):
        assert config["schema"][key][0]["tilt_schedule"] == "str?"
    assert config["schema"]["panel_start"] == config["schema"]["extra_pv_arrays"][0]["start"] == "str?"
    assert config["schema"]["pv_history"][0]["until"] == "str"
    assert config["schema"]["entity_pv_counter"] == config["schema"]["extra_inverters"][0]["entity_pv_counter"] == "str?"
    assert config["schema"]["reduce_inverter_writes"] == "bool"
    assert config["options"]["reduce_inverter_writes"] is False
    assert {"battery_layout", "panel_name", "panel_mppt"} <= config["schema"].keys()
    assert repository["url"] == "https://github.com/vsembobra/emhass"


def test_display_names_change_but_forecast_sensor_ids_stay_stable():
    sensors = pipeline._forecast_sensors({})
    assert {row[0] for row in sensors} == {
        "sensor.emhass_shadow_pv_forecast", "sensor.emhass_shadow_pv_forecast_p10",
        "sensor.emhass_shadow_load_forecast", "sensor.emhass_shadow_pv_forecast_day_ahead",
        "sensor.emhass_shadow_load_forecast_day_ahead", "sensor.emhass_shadow_weather_irradiance",
        "sensor.emhass_shadow_weather_cloud_cover", "sensor.emhass_shadow_weather_temperature",
    }
    assert all(row[2]["friendly_name"].startswith("Solar Reserve:") for row in sensors)
