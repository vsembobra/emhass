"""Panel settings validation: free-text formats, entity ids, all errors at once."""

import json
import sys
from pathlib import Path

import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import options_meta  # noqa: E402
import pipeline  # noqa: E402


@pytest.mark.parametrize(
    ("key", "value", "expected"),
    [
        ("tariff_cheap_windows", "23:00-07:00, 13:00 - 15:00,", "23:00-07:00, 13:00-15:00"),
        ("tariff_cheap_windows", "7:00-9:30", "07:00-09:30"),
        ("tariff_cheap_windows", "", ""),
        ("load_holidays", "1-1, 03-08, 02-29", "01-01,03-08,02-29"),
        ("time_zone", "Europe/Istanbul", "Europe/Istanbul"),
        ("tou_soc_entity_template", "number.inverter_program_{n}_soc", "number.inverter_program_{n}_soc"),
        ("tou_grid_charge_entity_template", "None", "none"),
        ("tou_grid_charge_on_option", "Grid & Gen", "Grid & Gen"),
    ],
)
def test_valid_text_settings_are_accepted_and_normalized(key, value, expected):
    assert options_meta.coerce_option(key, value) == expected


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("tariff_cheap_windows", "23-07", "ЧЧ:ММ-ЧЧ:ММ"),
        ("tariff_cheap_windows", "23:00-07:00, 25:00-26:00", "ЧЧ:ММ-ЧЧ:ММ"),
        ("tariff_cheap_windows", "07:00-07:00", "совпадают"),
        ("load_holidays", "02-30", "ММ-ДД"),
        ("load_holidays", "christmas", "ММ-ДД"),
        ("time_zone", "Europe/Istambul", "часовой пояс"),
        ("tou_soc_entity_template", "number.inverter_program_1_soc", "{n}"),
        ("tou_time_entity_template", "program {n} time", "сущность"),
    ],
)
def test_invalid_text_settings_are_rejected(key, value, message):
    with pytest.raises(ValueError, match=message):
        options_meta.coerce_option(key, value)


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("capacity_kwh", "nan", "нужно обычное число"),
        ("capacity_kwh", "inf", "нужно обычное число"),
        ("replan_minutes", "NaN", "нужно обычное число"),
        ("replan_minutes", "15.9", "нужно целое число"),
    ],
)
def test_numbers_must_be_finite_and_whole_where_required(key, value, message):
    with pytest.raises(ValueError, match=message):
        options_meta.coerce_option(key, value)


def test_whole_numbers_written_with_a_decimal_point_are_accepted():
    assert options_meta.coerce_option("replan_minutes", "15.0") == 15
    assert options_meta.coerce_option("capacity_kwh", "30,8") == 30.8


def test_entity_bindings_accept_ids_numbers_and_none():
    assert options_meta.coerce_entity("entity_load_power", " sensor.inverter_load ") == "sensor.inverter_load"
    assert options_meta.coerce_entity("entity_outdoor_temperature", "20") == "20"
    assert options_meta.coerce_entity("entity_grid_status", "NONE") == "none"
    assert options_meta.coerce_entity("entity_grid_status", "") == ""
    with pytest.raises(ValueError, match="sensor.inverter_load_power"):
        options_meta.coerce_entity("entity_load_power", "Sensor Load", "en")


def test_validate_reports_every_invalid_field_without_saving(monkeypatch):
    def no_network(*a, **kw):
        raise AssertionError("validation must not reach the Supervisor")

    monkeypatch.setattr(pipeline.urllib.request, "urlopen", no_network)
    errors = pipeline.validate_options(
        {
            "capacity_kwh": 999,
            "tariff_cheap_windows": "night",
            "entity_load_power": "load power",
            "min_soc_pct": 20,
        },
        lang="en",
    )
    assert set(errors) == {"capacity_kwh", "tariff_cheap_windows", "entity_load_power"}
    assert "HH:MM-HH:MM" in errors["tariff_cheap_windows"]


def test_save_with_invalid_fields_saves_nothing_and_lists_them(monkeypatch, tmp_path):
    (tmp_path / "options.json").write_text(json.dumps({"min_soc_pct": 10.0}))
    monkeypatch.setattr(pipeline, "DATA", tmp_path)

    def no_network(*a, **kw):
        raise AssertionError("an invalid save must not reach the Supervisor")

    monkeypatch.setattr(pipeline.urllib.request, "urlopen", no_network)
    with pytest.raises(pipeline.OptionErrors) as caught:
        pipeline.update_options({"min_soc_pct": 20, "time_zone": "Mars/Base", "load_holidays": "13-01"})
    assert set(caught.value.errors) == {"time_zone", "load_holidays"}
    assert json.loads((tmp_path / "options.json").read_text()) == {"min_soc_pct": 10.0}
