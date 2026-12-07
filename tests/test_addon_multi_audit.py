"""Audit rows (recorder and statistics) sum the roles of several inverters."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import charts  # noqa: E402
import pipeline  # noqa: E402

from tests.test_addon_multi_entities import multi_options  # noqa: E402
from tests.test_addon_pipeline_run import default_options  # noqa: E402

HOUR = datetime(2026, 6, 21, 9, tzinfo=UTC)  # daylight at 45N 34E


def _state(entity, value, at=None):
    at = at or HOUR - timedelta(minutes=30)
    return {"entity_id": entity, "state": str(value), "last_changed": at.isoformat()}


def _history(ent, values: dict, counters=None):
    """values: entity -> state value; every listed entity gets one sample."""
    history = {e: [_state(e, v)] for e, v in values.items()}
    for entity, (before, after) in (counters or {}).items():
        history[entity] = [
            _state(entity, before, HOUR - timedelta(minutes=30)),
            _state(entity, after, HOUR + timedelta(minutes=30)),
        ]
    return history


def _ent(**extra):
    return pipeline.resolve_entities(multi_options(**extra))


def _rows(ent, history, hours=None):
    return pipeline.build_audit_rows(history, hours or [HOUR], 45.0, 34.0, ent)


def test_two_inverters_sum_hourly_means():
    ent = _ent()
    history = _history(ent, {"sensor.inverter_load_power": 1000, "sensor.i2_load": 500})
    (row,) = _rows(ent, history)
    assert row["load_kw"] == pytest.approx(1.5)


def test_missing_slave_value_makes_sum_missing():
    ent = _ent()
    history = _history(ent, {"sensor.inverter_load_power": 1000})
    (row,) = _rows(ent, history)
    assert row["load_kw"] is None
    assert row["load_filter"] == "invalid_target"


def test_manual_constant_part_is_added():
    ent = _ent(entity_battery_power="0")
    history = _history(ent, {"sensor.inverter_battery_power": -400})
    (row,) = _rows(ent, history)
    assert row["battery_power_kw_raw_sign"] == pytest.approx(-0.4)


def test_export_counter_deltas_summed():
    ent = _ent()
    history = _history(
        ent, {}, counters={"sensor.inverter_total_energy_export": (10, 11), "sensor.i2_export": (5, 5.5)}
    )
    (row,) = _rows(ent, history)
    assert row["export_kwh"] == pytest.approx(1.5)
    history = _history(ent, {}, counters={"sensor.inverter_total_energy_export": (10, 11)})
    (row,) = _rows(ent, history)
    assert row["export_kwh"] is None


def test_soc_and_grid_from_master_only():
    ent = _ent()
    values = {"sensor.inverter_battery": 60, "sensor.i2_soc": 20}
    (row,) = _rows(ent, _history(ent, values))
    assert row["soc_mean"] == pytest.approx(0.6)


def test_single_rows_have_no_inverter_set_field():
    ent = pipeline.resolve_entities(default_options())
    (row,) = _rows(ent, _history(ent, {"sensor.inverter_load_power": 1000}))
    assert "inverter_set" not in row
    assert row["load_kw"] == pytest.approx(1.0)


def test_multi_rows_carry_the_inverter_set_fingerprint():
    ent = _ent()
    (row,) = _rows(ent, _history(ent, {}))
    assert row["inverter_set"] == pipeline.inverter_set_fingerprint(ent)


def _stats(ent, values: dict, change: dict | None = None):
    stamp = HOUR.timestamp() * 1000
    stats = {e: [{"start": stamp, "mean": v, "max": v, "min": v}] for e, v in values.items()}
    for entity, delta in (change or {}).items():
        stats[entity] = [{"start": stamp, "change": delta}]
    return stats


def test_statistics_rows_sum_and_missing_rule():
    ent = _ent()
    stats = _stats(
        ent,
        {"sensor.inverter_load_power": 1000, "sensor.i2_load": 500},
        {"sensor.inverter_total_energy_export": 1.0, "sensor.i2_export": 0.5},
    )
    (row,) = pipeline.statistics_rows(stats, [HOUR], ent, 45.0, 34.0)
    assert row["load_kw"] == pytest.approx(1.5)
    assert row["export_kwh"] == pytest.approx(1.5)
    assert row["inverter_set"] == pipeline.inverter_set_fingerprint(ent)
    stats = _stats(
        ent,
        {"sensor.inverter_load_power": 1000, "sensor.inverter_pv_power": 100, "sensor.i2_pv": 100},
    )
    (row,) = pipeline.statistics_rows(stats, [HOUR], ent, 45.0, 34.0)
    assert row["load_kw"] is None and row["load_filter"] == "invalid_target"


def test_statistics_single_has_no_inverter_set_field():
    ent = pipeline.resolve_entities(default_options())
    stats = _stats(ent, {"sensor.inverter_load_power": 1000})
    (row,) = pipeline.statistics_rows(stats, [HOUR], ent, 45.0, 34.0)
    assert "inverter_set" not in row


def test_live_pv_sums_inverters_and_none_if_one_missing(monkeypatch):
    opts = multi_options()
    readings = {"sensor.inverter_pv_power": 2000, "sensor.i2_pv": 1000, "sensor.inverter_battery": 55}

    def fake_get(path, timeout=10):
        entity = path.rsplit("/", 1)[-1]
        if entity not in readings:
            raise RuntimeError("unavailable")
        return {"state": str(readings[entity])}

    monkeypatch.setattr(pipeline, "ha_get", fake_get)
    pv, soc = charts._live(opts)
    assert pv == pytest.approx(3.0) and soc == pytest.approx(55.0)
    del readings["sensor.i2_pv"]
    pv, soc = charts._live(opts)
    assert pv is None and soc == pytest.approx(55.0)


def test_statistics_hour_kept_when_only_master_has_stats():
    ent = _ent()
    stats = _stats(
        ent,
        {
            "sensor.inverter_load_power": 1000,
            "sensor.inverter_load_ups_power": 300,
            "sensor.inverter_pv_power": 2000,
            "sensor.inverter_battery": 60,
        },
    )
    (row,) = pipeline.statistics_rows(stats, [HOUR], ent, 45.0, 34.0)
    assert row["load_kw"] is None and row["pv_measured_kw"] is None
    assert row["load_filter"] == "invalid_target"
    assert row["soc_mean"] == pytest.approx(0.6)
    assert row["grid_quality"] == "lts_assumed_up"


def test_statistics_hour_dropped_when_master_has_no_load_or_pv_stats():
    ent = _ent()
    stats = _stats(ent, {"sensor.i2_load": 500, "sensor.i2_pv": 100, "sensor.inverter_battery": 60})
    assert pipeline.statistics_rows(stats, [HOUR], ent, 45.0, 34.0) == []
