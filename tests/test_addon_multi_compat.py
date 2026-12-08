"""Single-inverter reports stay as in 0.21.1; the multi fields are in the report."""

import json
import sys
from pathlib import Path

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import pipeline  # noqa: E402

from tests.fixture_clock import fixture_clock  # noqa: E402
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


def test_single_report_matches_baseline(fake_site):  # noqa: F811
    # The baseline is this fixture run on 0.21.1 (commit e0601764) at the fixed clock.
    with fixture_clock():
        report = pipeline.run()
    for key in NEW_KEYS:
        report["data"].pop(key)
    got = _normalised(json.loads(json.dumps(report, default=str)), str(fake_site["data"]))
    assert got == json.loads(BASELINE.read_text(encoding="utf-8"))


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
    assert two["available"] is True  # the zone mismatch note names no inverter prefix
    assert any("зона 3" in n for n in data["inverter_state_fallback"])


def test_inverter_with_prefixed_note_is_unavailable(fake_site):  # noqa: F811
    _setup(fake_site, "independent")
    fake_site["states"]["number.i2_program_2_soc"] = "unavailable"
    data = pipeline.run()["data"]
    one, two = data["inverters"]
    assert one["available"] is True
    assert two["available"] is False
    assert two["notes"] and all(n.startswith("Инвертор 2:") for n in two["notes"])
