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
import power_flow  # noqa: E402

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

    def fake_get(path, timeout=10, *, fresh):
        assert fresh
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


# -- the inverter set changes: history is rebuilt or excluded ----------------

import json  # noqa: E402

import learning  # noqa: E402
import pandas as pd  # noqa: E402

SITE = {"latitude": 45.0, "longitude": 34.0, "time_zone": "UTC", "max_charge_kw": None}


def _now_hour():
    return datetime.now(UTC).replace(minute=0, second=0, microsecond=0)


def _old_row(hour, **extra):
    row = {
        "start_utc": hour.isoformat().replace("+00:00", ".000Z"),
        "load_kw": 1.0,
        "pv_measured_kw": 0.5,
        "load_filter": "keep",
        "pv_filter": "keep",
        "soc_mean": 0.55,
        "raw_grid_status": "outage",
        "grid_quality": "recorded_outage",
    }
    row.update(extra)
    return row


def _write_audit(path, rows):
    pipeline.data_store.write_text(path, "".join(json.dumps(r) + "\n" for r in rows))


@pytest.fixture
def audit_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    return tmp_path


def _fake_recorder(monkeypatch, values):
    def fetch(start, end, entities):
        stamp = (start - timedelta(minutes=1)).isoformat()
        return {
            e: [{"entity_id": e, "state": str(values[e]), "last_changed": stamp}]
            for e in entities
            if e in values
        }

    monkeypatch.setattr(pipeline, "fetch_history", fetch)


BOTH = {
    "sensor.inverter_load_power": 1000,
    "sensor.i2_load": 500,
    "sensor.inverter_pv_power": 2000,
    "sensor.i2_pv": 1000,
}


def test_unchanged_set_is_noop(audit_dir, monkeypatch):
    ent = pipeline.resolve_entities(multi_options())
    fp = pipeline.inverter_set_fingerprint(ent)
    path = audit_dir / "hourly_audit.jsonl"
    _write_audit(path, [_old_row(_now_hour() - timedelta(hours=3), inverter_set=fp)])
    before = pipeline.data_store.read_text(path)
    monkeypatch.setattr(pipeline, "fetch_history", lambda *a: pytest.fail("no fetch"))
    result = pipeline.refresh_inverter_set(SITE, ent, 365)
    assert result == {"changed": False, "rebuilt_rows": 0, "excluded_rows": 0}
    assert pipeline.data_store.read_text(path) == before


def test_single_audit_without_field_is_noop_for_single(audit_dir):
    ent = pipeline.resolve_entities(default_options())
    path = audit_dir / "hourly_audit.jsonl"
    _write_audit(path, [_old_row(_now_hour() - timedelta(hours=3))])
    assert pipeline.refresh_inverter_set(SITE, ent, 365)["changed"] is False


def test_added_inverter_rebuilds_recorder_hours(audit_dir, monkeypatch):
    ent = pipeline.resolve_entities(multi_options())
    fp = pipeline.inverter_set_fingerprint(ent)
    hour = _now_hour() - timedelta(hours=5)
    path = audit_dir / "hourly_audit.jsonl"
    _write_audit(path, [_old_row(hour + timedelta(hours=i)) for i in range(2)])
    _fake_recorder(monkeypatch, BOTH)
    result = pipeline.refresh_inverter_set(SITE, ent, 365)
    assert result == {"changed": True, "rebuilt_rows": 2, "excluded_rows": 0}
    audit = pipeline._read_audit()
    assert len(audit) == 2
    assert audit["load_kw"].tolist() == pytest.approx([1.5, 1.5])
    assert audit["pv_measured_kw"].tolist() == pytest.approx([3.0, 3.0])
    assert set(audit["inverter_set"]) == {fp}
    # a second call finds nothing to do
    assert pipeline.refresh_inverter_set(SITE, ent, 365)["changed"] is False


def test_unrebuildable_hours_excluded_from_training(audit_dir, monkeypatch):
    ent = pipeline.resolve_entities(multi_options())
    fp = pipeline.inverter_set_fingerprint(ent)
    old = _now_hour() - timedelta(days=40)
    recent = _now_hour() - timedelta(hours=4)
    path = audit_dir / "hourly_audit.jsonl"
    _write_audit(path, [_old_row(old), _old_row(recent)])
    _fake_recorder(monkeypatch, BOTH)

    def stats(start, end, ids):  # master-only statistics, new inverter has none
        out = {}
        for e, v in {"sensor.inverter_load_power": 1000, "sensor.inverter_pv_power": 2000}.items():
            out[e] = [
                {"start": (old + timedelta(hours=h)).timestamp() * 1000, "mean": v, "max": v, "min": v}
                for h in range(24)
            ]
        return out

    monkeypatch.setattr(pipeline, "fetch_statistics", stats)
    result = pipeline.refresh_inverter_set(SITE, ent, 365)
    assert result == {"changed": True, "rebuilt_rows": 1, "excluded_rows": 1}
    audit = pipeline._read_audit()
    excluded = audit.loc[pd.Timestamp(old)]
    assert excluded["pv_filter"] == "inverter_set" and excluded["load_filter"] == "inverter_set"
    assert excluded["inverter_set"] == fp
    assert excluded["load_kw"] == 1.0  # old values kept
    assert not learning.pv_target_mask(audit).loc[pd.Timestamp(old)]
    assert not learning.load_target_mask(audit).loc[pd.Timestamp(old)]
    assert audit.loc[pd.Timestamp(recent), "load_kw"] == pytest.approx(1.5)


def test_outage_fields_kept_on_excluded_rows(audit_dir, monkeypatch):
    ent = pipeline.resolve_entities(multi_options())
    old = _now_hour() - timedelta(days=40)
    _write_audit(audit_dir / "hourly_audit.jsonl", [_old_row(old)])
    monkeypatch.setattr(pipeline, "fetch_statistics", lambda *a: {})
    result = pipeline.refresh_inverter_set(SITE, ent, 365)
    assert result["excluded_rows"] == 1
    row = pipeline._read_audit().loc[pd.Timestamp(old)]
    assert row["raw_grid_status"] == "outage"
    assert row["soc_mean"] == pytest.approx(0.55)


def test_statistics_days_caps_how_far_back_statistics_are_tried(audit_dir, monkeypatch):
    ent = pipeline.resolve_entities(multi_options())
    old = _now_hour() - timedelta(days=40)
    _write_audit(audit_dir / "hourly_audit.jsonl", [_old_row(old)])
    monkeypatch.setattr(pipeline, "fetch_statistics", lambda *a: pytest.fail("too old"))
    result = pipeline.refresh_inverter_set(SITE, ent, 10)
    assert result["excluded_rows"] == 1


def test_reverted_to_master_drops_the_field(audit_dir, monkeypatch):
    ent = pipeline.resolve_entities(default_options())
    hour = _now_hour() - timedelta(hours=5)
    old = _now_hour() - timedelta(days=40)
    _write_audit(
        audit_dir / "hourly_audit.jsonl",
        [_old_row(old, inverter_set="abc"), _old_row(hour, inverter_set="abc")],
    )
    _fake_recorder(monkeypatch, {"sensor.inverter_load_power": 1000, "sensor.inverter_pv_power": 2000})
    monkeypatch.setattr(pipeline, "fetch_statistics", lambda *a: {})
    result = pipeline.refresh_inverter_set(SITE, ent, 365)
    assert result == {"changed": True, "rebuilt_rows": 1, "excluded_rows": 1}
    raw = pipeline.data_store.read_text(audit_dir / "hourly_audit.jsonl")
    assert all("inverter_set" not in json.loads(line) for line in raw.splitlines())


def _main_with_audit(monkeypatch, tmp_path, order, refresh):
    import main
    import retrain

    monkeypatch.setattr(main, "DATA", tmp_path)
    (tmp_path / "hourly_audit.jsonl").write_text("{}\n")
    monkeypatch.setattr(main, "configuration_ready", lambda: True)
    monkeypatch.setattr(main.pipeline, "sync_options", lambda: {})
    monkeypatch.setattr(main, "_refresh_inverter_set", refresh)
    monkeypatch.setattr(
        retrain, "retrain_if_due", lambda force=False: order.append(f"retrain force={force}")
    )
    runs = []
    monkeypatch.setattr(
        main.pipeline, "run", lambda **kwargs: order.append("plan") or runs.append(kwargs)
    )
    main.RUNS = runs
    main.STATE["running"] = False
    main.STATE.pop("inverter_set_refresh", None)
    return main


def test_changed_set_forces_retrain_instead_of_scheduled_one(monkeypatch, tmp_path):
    order = []
    state = {}

    def refresh():
        state["info"] = {"changed": True, "rebuilt_rows": 3, "excluded_rows": 1}
        main.STATE["inverter_set_refresh"] = state["info"]
        return True

    main = _main_with_audit(monkeypatch, tmp_path, order, refresh)
    main.run_pipeline()
    assert order == ["retrain force=True", "plan"]
    assert main.RUNS[-1]["inverter_set_refresh"] == state["info"]
    # the next run has nothing to rebuild: the report must not repeat it
    monkeypatch.setattr(main, "_refresh_inverter_set", lambda: False)
    main.run_pipeline()
    assert main.RUNS[-1]["inverter_set_refresh"] is None


def test_unchanged_set_keeps_scheduled_retrain(monkeypatch, tmp_path):
    order = []
    main = _main_with_audit(monkeypatch, tmp_path, order, lambda: False)
    main.run_pipeline()
    assert order == ["retrain force=False", "plan"]


def test_refresh_failure_never_blocks_the_plan(monkeypatch, tmp_path):
    order = []

    def boom():
        raise RuntimeError("history unavailable")

    main = _main_with_audit(monkeypatch, tmp_path, order, boom)
    main.run_pipeline()
    assert order == ["retrain force=False", "plan"]
    assert main.STATE["inverter_set_refresh"] == {"error": "history unavailable"}
    assert main.RUNS[-1]["inverter_set_refresh"] == {"error": "history unavailable"}



def test_outage_reserve_skips_rows_of_an_older_inverter_set():
    """A row kept from another set holds a partial critical load: never size the reserve on it."""
    index = pd.date_range("2026-12-01T00:00Z", periods=4, freq="h")
    audit = pd.DataFrame(
        {
            "grid_quality": ["recorded_outage", "recorded_outage", "low_grid_voltage", "normal"],
            "critical_load_kw": [0.4, 1.2, 1.1, 2.0],
            "load_filter": ["inverter_set", "grid_quality", "keep", "keep"],
        },
        index=index,
    )
    observations = pipeline.outage_load_observations(audit)
    assert [(o.start, o.kw) for o in observations] == [
        (index[1].to_pydatetime(), 1.2),
        (index[2].to_pydatetime(), 1.1),
    ]
    # Audits written before the field existed keep every outage row.
    old = pipeline.outage_load_observations(audit.drop(columns="load_filter"))
    assert [o.kw for o in old] == [0.4, 1.2, 1.1]


def test_cold_start_load_skips_rows_of_an_older_inverter_set():
    """The minimum-autonomy load is a real value: rows of another set hold a partial sum."""
    index = pd.date_range("2026-12-01T00:00Z", periods=3, freq="h")
    audit = pd.DataFrame(
        {
            "critical_load_kw": [0.2, 1.0, 1.0],
            "load_filter": ["inverter_set", "keep", "keep"],
        },
        index=index,
    )
    assert pipeline.cold_start_kw(audit) == pytest.approx(1.0)
    # Audits written before the field existed keep every row.
    assert pipeline.cold_start_kw(audit.drop(columns="load_filter")) == pytest.approx(
        float(pd.Series([0.2, 1.0, 1.0]).quantile(0.9))
    )
    assert pipeline.cold_start_kw(audit.iloc[:1]) == 0.5


def test_power_flow_preserves_signs_and_never_shows_partial_inverter_sums(monkeypatch):
    readings = {
        "sensor.inverter_battery": "75",
        "binary_sensor.inverter_grid": "on",
        "sensor.inverter_pv_power": "2400",
        "sensor.i2_pv": "1000",
        "sensor.inverter_load_power": "800",
        "sensor.i2_load": "700",
        "sensor.inverter_grid_power": "-400",
        "sensor.inverter_battery_power": "-900",
        "sensor.i2_batt": "-600",
    }

    def get(path, timeout, fresh):
        assert fresh and path != "/api/states/0"
        return {"state": readings[path.rsplit("/", 1)[1]]}

    monkeypatch.setattr(pipeline, "ha_get", get)
    assert power_flow.Sensors(multi_options()).snapshot() == {
        "soc": 75, "grid_state": "on", "backup": None, "non_backup": None,
        "solar": 3.4, "home": 1.5, "grid": -0.4, "battery": -1.5,
    }
    readings["sensor.i2_batt"] = "unavailable"
    readings["sensor.i2_pv"] = "nan"
    readings["sensor.inverter_grid_power"] = "0"
    assert power_flow.Sensors(multi_options()).snapshot() == {
        "soc": 75, "grid_state": "on", "backup": None, "non_backup": None,
        "solar": None, "home": 1.5, "grid": 0, "battery": None,
    }


def test_live_sensor_changes_keep_unmodified_values_and_drop_missing_inverters():
    sensors = power_flow.Sensors(multi_options())
    assert "0" not in sensors.ids
    sensors.update({"a": {
        "sensor.inverter_battery": {"s": "68.5"},
        "sensor.inverter_pv_power": {"s": "1000"},
        "sensor.i2_pv": {"s": "2000"},
        "binary_sensor.inverter_grid": {"s": "on"},
    }})
    assert sensors.values()["solar"] == 3
    sensors.update({"c": {
        "sensor.inverter_battery": {"+": {"a": {"friendly_name": "Battery"}}},
        "sensor.i2_pv": {"+": {"s": "550"}},
        "binary_sensor.inverter_grid": {"+": {"s": "off"}},
    }})
    assert sensors.values()["solar"] == 1.55
    assert sensors.values()["grid_state"] == "off"
    assert sensors.values()["soc"] == 68.5
    sensors.update({"r": ["sensor.i2_pv", "binary_sensor.inverter_grid"]})
    assert sensors.values()["solar"] is None
    assert sensors.values()["grid_state"] == "unknown"


def test_separate_banks_use_same_weighting_in_recorder_statistics_and_live_flow():
    import power_flow

    opts = multi_options(capacity_kwh=30)
    opts.update(capacity_kwh=10, battery_layout="separate")
    ent = pipeline.resolve_entities(opts)
    values = {"sensor.inverter_load_power": 1000, "sensor.inverter_battery": 60, "sensor.i2_soc": 20}
    (row,) = _rows(ent, _history(ent, values))
    assert row["soc_mean"] == pytest.approx(0.3)
    (row,) = pipeline.statistics_rows(_stats(ent, values), [HOUR], ent, 45.0, 34.0)
    assert row["soc_mean"] == pytest.approx(0.3)
    sensors = power_flow.Sensors(opts)
    assert "sensor.i2_soc" in sensors.ids
    sensors.states.update(values)
    assert sensors.values()["soc"] == 30
    sensors.states.pop("sensor.i2_soc")
    assert sensors.values()["soc"] is None
    assert pipeline.inverter_set_fingerprint(ent) != pipeline.inverter_set_fingerprint(_ent())


def test_manual_training_refreshes_history_first(monkeypatch, tmp_path):
    order = []
    main = _main_with_audit(monkeypatch, tmp_path, order, lambda: order.append("refresh"))
    main.run_retrain()
    assert order == ["refresh", "retrain force=True"]
