"""Reading every inverter's state and checking the shared battery."""

import sys
from pathlib import Path

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import pipeline  # noqa: E402

from tests.test_addon_multi_entities import multi_options  # noqa: E402
from tests.test_addon_pipeline_run import ZONE_TIMES, fake_site  # noqa: E402, F401


def _extra_states(states: dict, time_shift: dict | None = None) -> None:
    for n, at in enumerate(ZONE_TIMES, start=1):
        states[f"number.i2_program_{n}_soc"] = "30"
        states[f"time.i2_program_{n}_time"] = (time_shift or {}).get(n, at)
    states["sensor.i2_soc"] = "60"


def _setup(site, topology="independent", **extra):
    opts = multi_options(**extra)
    opts["inverter_topology"] = topology
    site["setup"](**opts)
    _extra_states(site["states"])


def _checks(site) -> dict | None:
    path = site["data"] / "inverter_checks.json"
    return pipeline.data_store.read_json(path) if pipeline.data_store.exists(path) else None


def test_zone_time_mismatch_blocks_writes(fake_site):  # noqa: F811
    _setup(fake_site, "independent")
    fake_site["states"]["time.i2_program_3_time"] = "09:00:00"
    ent = pipeline.resolve_entities(pipeline.options())
    programs, notes = pipeline.inverter_programs(ent)
    assert set(programs) == {0, 1}  # by position: names may repeat
    assert notes == ["зона 3: 10:00 у Инвертор 1, 09:00 у Инвертор 2"]
    fake_site["setup"](apply_mode=True)
    report = pipeline.run()
    assert not [s for s in fake_site["services"] if s[1] in ("set_value", "select_option")]
    assert any("зона 3" in n for n in report["data"]["inverter_state_fallback"])
    assert "в инвертор ничего не записано" in report["summary"]
    assert set(report["advisory"]["programs_by_inverter"]) == {"Инвертор 1", "Инвертор 2"}


def test_unavailable_slave_zone_blocks_writes(fake_site):  # noqa: F811
    _setup(fake_site, "independent")
    fake_site["states"]["number.i2_program_3_soc"] = "unavailable"
    ent = pipeline.resolve_entities(pipeline.options())
    programs, notes = pipeline.inverter_programs(ent)
    assert notes == ["Инвертор 2: зоны [3] недоступны"]
    fake_site["setup"](apply_mode=True)
    report = pipeline.run()
    assert not [s for s in fake_site["services"] if s[1] in ("set_value", "select_option")]
    assert any("зоны [3] недоступны" in n for n in report["data"]["inverter_state_fallback"])


def test_divergence_needs_two_runs(fake_site):  # noqa: F811
    _setup(fake_site, "parallel")
    fake_site["states"]["sensor.i2_soc"] = "70"
    ent = pipeline.resolve_entities(pipeline.options())
    assert pipeline.shared_battery_check(ent, 10.0) == []
    assert _checks(fake_site) == {"divergent_runs": 1}
    assert pipeline.shared_battery_check(ent, 10.0) == ["похоже, батареи раздельные: SOC 60% и 70%"]
    assert _checks(fake_site) == {"divergent_runs": 2}
    fake_site["states"]["sensor.i2_soc"] = "62"
    assert pipeline.shared_battery_check(ent, 10.0) == []
    assert _checks(fake_site) == {"divergent_runs": 0}


def test_divergence_threshold_is_strict(fake_site):  # noqa: F811
    _setup(fake_site, "parallel")
    _battery_power(fake_site, "0", "0")  # idle: the bare threshold
    fake_site["states"]["sensor.i2_soc"] = "63"
    ent = pipeline.resolve_entities(pipeline.options())
    pipeline.shared_battery_check(ent, 10.0)
    assert _checks(fake_site) == {"divergent_runs": 0}


def test_unavailable_slave_soc_does_not_count(fake_site):  # noqa: F811
    _setup(fake_site, "parallel")
    ent = pipeline.resolve_entities(pipeline.options())
    fake_site["states"]["sensor.i2_soc"] = "80"
    pipeline.shared_battery_check(ent, 10.0)
    fake_site["states"]["sensor.i2_soc"] = "unavailable"
    assert pipeline.shared_battery_check(ent, 10.0) == []
    assert _checks(fake_site) == {"divergent_runs": 1}


def test_single_never_creates_the_checks_file(fake_site):  # noqa: F811
    report = pipeline.run()
    assert _checks(fake_site) is None
    assert "programs_by_inverter" not in report["advisory"]


def test_parallel_reads_only_master_programs(fake_site):  # noqa: F811
    _setup(fake_site, "parallel")
    fake_site["states"]["time.i2_program_3_time"] = "09:00:00"
    fake_site["states"]["number.i2_program_3_soc"] = "unavailable"
    report = pipeline.run()
    assert list(report["advisory"]["programs_by_inverter"]) == ["Инвертор 1"]
    assert not any("зона 3" in n or "Инвертор 2" in n for n in report["data"]["inverter_state_fallback"])


def test_divergence_counter_write_failure_never_crashes(fake_site, monkeypatch):  # noqa: F811
    _setup(fake_site, "parallel")
    fake_site["states"]["sensor.i2_soc"] = "70"
    ent = pipeline.resolve_entities(pipeline.options())

    def fail(path, value):
        raise OSError("disk full")

    monkeypatch.setattr(pipeline.data_store, "write_json", fail)
    assert pipeline.shared_battery_check(ent, 10.0) == []
    assert _checks(fake_site) is None


def _battery_power(site, master_w: str, extra_w: str) -> None:
    site["states"]["sensor.inverter_battery_power"] = master_w
    site["states"]["sensor.i2_batt"] = extra_w


def test_divergence_tolerates_sensor_lag_at_high_power(fake_site):  # noqa: F811
    """Two SOC sensors polled minutes apart differ by more at 12 kW."""
    _setup(fake_site, "parallel")
    _battery_power(fake_site, "6000", "6000")  # 12 kW on 10 kWh: +10 pp
    fake_site["states"]["sensor.i2_soc"] = "68"  # 8 pp from the master
    ent = pipeline.resolve_entities(pipeline.options())
    for _ in range(2):
        assert pipeline.shared_battery_check(ent, 10.0) == []
    assert _checks(fake_site) == {"divergent_runs": 0}
    _battery_power(fake_site, "-6000", "-6000")  # charging: the sign does not matter
    assert pipeline.shared_battery_check(ent, 10.0) == []
    assert _checks(fake_site) == {"divergent_runs": 0}


def test_idle_divergence_counts(fake_site):  # noqa: F811
    _setup(fake_site, "parallel")
    _battery_power(fake_site, "0", "0")
    fake_site["states"]["sensor.i2_soc"] = "65"  # 5 pp, battery idle
    ent = pipeline.resolve_entities(pipeline.options())
    assert pipeline.shared_battery_check(ent, 10.0) == []
    assert _checks(fake_site) == {"divergent_runs": 1}
    assert pipeline.shared_battery_check(ent, 10.0) == ["похоже, батареи раздельные: SOC 60% и 65%"]


def test_unknown_battery_power_skips_the_check(fake_site):  # noqa: F811
    _setup(fake_site, "parallel")
    _battery_power(fake_site, "0", "0")
    fake_site["states"]["sensor.i2_soc"] = "70"
    ent = pipeline.resolve_entities(pipeline.options())
    pipeline.shared_battery_check(ent, 10.0)
    assert _checks(fake_site) == {"divergent_runs": 1}
    _battery_power(fake_site, "0", "unavailable")
    assert pipeline.shared_battery_check(ent, 10.0) == []
    assert _checks(fake_site) == {"divergent_runs": 1}  # unchanged
