"""Single-inverter reports stay as in 0.21.1; the multi fields are in the report."""

import json
import sys
from pathlib import Path

import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import pipeline  # noqa: E402

from tests.fixture_clock import fixture_clock  # noqa: E402
from tests.test_addon_multi_entities import EXTRA  # noqa: E402
from tests.test_addon_multi_state import _setup  # noqa: E402
from tests.test_addon_pipeline_run import fake_site  # noqa: E402, F401

BASELINE = Path(__file__).parent / "fixtures" / "report_single_0_21_1.json"
NEW_KEYS = ("topology", "inverters", "pv_arrays")


def _normalised(value, root: str):
    """JSON round trip with the run's temp directory made constant."""
    if isinstance(value, dict):
        return {k: _normalised(v, root) for k, v in value.items()}
    if isinstance(value, list):
        return [_normalised(v, root) for v in value]
    if isinstance(value, str):
        return value.replace(root, "<DATA>")
    return value


def test_single_report_matches_baseline(fake_site, monkeypatch):  # noqa: F811
    # The baseline is this fixture run on 0.21.1 (commit e0601764) at the fixed clock,
    # re-recorded on 0.21.1 at the made-up site location when the built-in one was removed.
    # Exercise the original cloud-only forecast when the provider does
    # not deliver the complete set of irradiance fields.
    archive = pipeline.archive_weather

    def cloud_only(site):
        weather, name, stale = archive(site)
        return weather.assign(direct_normal_irradiance=float("nan")), name, stale

    monkeypatch.setattr(pipeline, "archive_weather", cloud_only)
    with fixture_clock():
        report = pipeline.run()
    for key in NEW_KEYS:
        report["data"].pop(key)
    report["data"]["self_learning"].pop("pv_nowcast")  # added in 0.23.0
    report["data"].pop("snow")  # added in 0.24.0
    report["data"]["self_learning"].pop("pv_checks")  # added in 0.28.0
    report["data"]["self_learning"].pop("pv_ensemble")  # added in 0.28.0
    report["data"]["self_learning"].pop("pv_solcast")  # added in 0.35.0
    report.pop("inverter_writes")  # added in 0.41.0
    report["advisory"].pop("off_grid_since_utc")  # added in 0.41.0
    report["advisory"].pop("writes_paused")  # added in 0.41.0
    replay = report.pop("replay")  # added in 0.43.0
    limits = report["data"].pop("battery_limits")
    for key in ("capacity_kwh", "min_soc_pct", "max_discharge_kw", "discharge_efficiency"):
        assert limits[key] == pytest.approx(replay["options"][key])
    report["data"].pop("weather_comparison")  # added in 0.43.0
    report["data"].pop("pv_sources")
    # Learning metadata postdates 0.21.1. Check both fields explicitly before
    # comparing all remaining values with the original single-inverter report.
    assert report["data"].pop("pv_method") == "fallback"
    assert report["data"]["self_learning"]["load"].pop("min_pairs") == 48
    checks = report["data"]["entity_checks"]
    [counter] = [c for c in checks if c["key"] == "entity_pv_counter"]
    assert counter["status"] == "skipped"
    checks.remove(counter)
    report.pop("outage_stats")  # added in 0.42.0
    got = _normalised(json.loads(json.dumps(report, default=str)), str(fake_site["data"]))
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    baseline["data"]["self_learning"].pop("pv")  # PV daily correction removed in 0.28.0
    baseline["apply_deferred"] = {"count": baseline["apply_deferred"]["count"]}  # write interval removed in 0.41.0
    assert got == baseline


def test_single_report_fields(fake_site):  # noqa: F811
    data = pipeline.run()["data"]
    assert data["topology"] == "single"
    assert data["pv_arrays"] == [{"name": "Поле 1", "kwp": 7.0, "tilt_deg": 26.0, "azimuth_deg": 195.0}]
    [master] = data["inverters"]
    assert master["name"] == "Инвертор 1"
    assert master["available"] is True and master["notes"] == []
    assert set(master["values"]) == set(pipeline.SUMMED_FIELDS)


def test_multi_report_fields_present(fake_site):  # noqa: F811
    _setup(fake_site, "independent")
    fake_site["setup"](
        extra_pv_arrays=[{"name": "Запад", "kwp": 3, "tilt_deg": 30, "azimuth_deg": 270}]
    )
    fake_site["states"]["sensor.i2_load"] = "500"
    fake_site["states"]["sensor.inverter_load_power"] = "1500"
    fake_site["states"]["sensor.i2_pv"] = "unavailable"
    fake_site["states"]["time.i2_program_3_time"] = "09:00:00"  # blocks writes: i2 note
    data = pipeline.run()["data"]
    assert data["topology"] == "independent"
    assert data["pv_arrays"][1] == {"name": "Запад", "kwp": 3.0, "tilt_deg": 30.0, "azimuth_deg": 270.0}
    one, two = data["inverters"]
    assert (one["name"], two["name"]) == ("Инвертор 1", "Инвертор 2")
    assert one["values"]["load_kw"] == 1.5 and two["values"]["load_kw"] == 0.5
    assert two["values"]["pv_measured_kw"] is None
    assert two["values"]["critical_load_kw"] is None  # no entity configured
    assert two["values"]["grid_power_kw_raw_sign"] == 0.0  # manual constant "0"
    assert one["available"] is True and one["notes"] == []
    # The zone mismatch blocks every write: shown on each non-master inverter.
    assert two["available"] is True
    assert two["notes"] == ["зона 3: 10:00 у Инвертор 1, 09:00 у Инвертор 2"]
    assert any("зона 3" in n for n in data["inverter_state_fallback"])


def test_set_level_notes_reach_every_non_master_inverter(fake_site):  # noqa: F811
    _setup(fake_site, "parallel")
    fake_site["setup"](
        extra_inverters=[
            {**EXTRA, "name": "Инвертор 2"},
            {**EXTRA, "name": "Инвертор 3", "entity_load_power": "sensor.i3_load",
             "entity_pv_power": "sensor.i3_pv", "entity_battery_power": "sensor.i3_batt",
             "entity_export_counter": "sensor.i3_export", "entity_battery_soc": "sensor.i3_soc"},
        ]
    )
    ent = pipeline.resolve_entities(pipeline.options())
    notes = [
        "SOC батареи (sensor.inverter_battery) недоступен — взят из аудита за 10:00 UTC",
        "похоже, батареи раздельные: SOC 60% и 70%",
        "Инвертор 3: зоны [2] недоступны",
    ]
    one, two, three = pipeline.inverter_report(pipeline.options(), ent, notes, notes[:1])
    assert one["available"] is False and one["notes"] == []
    assert two["available"] is True
    assert two["notes"] == ["похоже, батареи раздельные: SOC 60% и 70%"]
    assert three["available"] is False
    assert three["notes"] == [
        "Инвертор 3: зоны [2] недоступны",
        "похоже, батареи раздельные: SOC 60% и 70%",
    ]


def test_panel_marks_inverter_with_notes_as_not_available():
    js = (ADDON / "frontend" / "src" / "overviewCards.js").read_text(encoding="utf-8")
    html = (ADDON / "frontend" / "src" / "messages.js").read_text(encoding="utf-8")
    assert "inv_blocked" in js
    assert html.count("inv_blocked:") == 2  # Russian and English


def test_inverter_with_prefixed_note_is_unavailable(fake_site):  # noqa: F811
    _setup(fake_site, "independent")
    fake_site["states"]["number.i2_program_2_soc"] = "unavailable"
    data = pipeline.run()["data"]
    one, two = data["inverters"]
    assert one["available"] is True
    assert two["available"] is False
    assert two["notes"] and all(n.startswith("Инвертор 2:") for n in two["notes"])


def test_single_report_with_full_irradiance(fake_site):  # noqa: F811
    with fixture_clock():
        report = pipeline.run()
    assert report["pv_forecast_kwh_24h"] == {"p10": 9.04, "p50": 30.49, "p90": 35.22}
    assert report["pv_forecast_kwh_day2"] == {"p10": 9.21, "p50": 31.01, "p90": 35.47}
