"""The map compares independent MPPTs and never substitutes zero for missing data."""

import sys
from pathlib import Path

import pandas as pd
import pytest

ADDON = Path(__file__).resolve().parents[1] / "addon_emhass_shadow"
sys.path[:0] = [str(ADDON / "app"), str(ADDON / "src")]
import pipeline  # noqa: E402
import settings_lists  # noqa: E402
import shading  # noqa: E402

from emhass.pv_quantiles import PvGeometry, clear_sky_power_kw  # noqa: E402


def site():
    return {
        "latitude": 45,
        "longitude": 0,
        "time_zone": "Europe/Paris",
        "panel_kwp": 4,
        "panel_tilt_deg": 25,
        "panel_azimuth_deg": 180,
        "panel_mppt": "sensor.one",
        "extra_pv_arrays": [
            {"name": "West", "kwp": 3, "tilt_deg": 30, "azimuth_deg": 255, "mppt": "sensor.two"}
        ],
    }


def test_wiring():
    opts = site()
    assert settings_lists.extra_pv_arrays(opts["extra_pv_arrays"]) == opts["extra_pv_arrays"]
    with pytest.raises(ValueError):
        settings_lists.mppt_sensor("switch.bad", "ru")
    opts["panel_mppt"] = "sensor.two"
    with pytest.raises(settings_lists.WiringError):
        settings_lists.check_topology(opts)
    opts["panel_mppt"] = ""
    assert shading.analyze(opts, pd.DataFrame(), {}, None)["status"] == "setup"


@pytest.mark.parametrize("fraction,expected", [(1, False), (0.60, True), (0.85, False)])
def test_physical_normalization_and_filters(fraction, expected):
    times = pd.date_range("2026-06-18 11:00", periods=10, freq="D", tz="UTC")
    stats = {}
    total = 0
    for sensor, geom, factor in [
        ("sensor.one", PvGeometry(45, 0, 25, 180, 4), fraction),
        ("sensor.two", PvGeometry(45, 0, 30, 255, 3), 1),
    ]:
        power = clear_sky_power_kw(geom, times + pd.Timedelta(minutes=30)).to_numpy() * factor
        total += power
        stats[sensor] = [
            {"start": int(t.timestamp() * 1000), "mean": p * 1000} for t, p in zip(times, power)
        ]
    audit = pd.DataFrame(
        {"pv_filter": "keep", "possible_pv_curtailment": False, "pv_measured_kw": total},
        index=times,
    )
    stats["sensor.one"].pop()
    audit.loc[times[0], "possible_pv_curtailment"] = True
    audit.loc[times[1], "pv_measured_kw"] = 0
    for stat in stats.values():
        stat[2]["mean"] *= 0.2
    audit.loc[times[2], "pv_measured_kw"] *= 0.2
    data = shading.analyze(site(), audit, stats, pipeline._stat_hour)
    one, two = data["arrays"]
    assert one["hours"] == two["hours"] == 6
    assert any(c["suspect"] for c in one["cells"]) == expected
    assert not any(c["suspect"] for c in two["cells"])


def test_independent_days():
    rows = pd.DataFrame(
        {
            "date": [1, 1, 1, 1, 2, 3, 4, 5, 6, 7],
            "az": 90,
            "el": 40,
            "hour": 9,
            "loss": [0.4] * 7 + [0] * 3,
        }
    )
    assert not shading.cells(rows[:7])[0]["suspect"]
    assert shading.cells(rows[:8])[0]["suspect"]
    assert not shading.cells(rows)[0]["suspect"]


def test_ha_history_request(monkeypatch):
    monkeypatch.setattr(pipeline, "options", site)
    monkeypatch.setattr(pipeline.data_store, "exists", lambda path: True)
    monkeypatch.setattr(
        pipeline, "ha_get", lambda *a, **kw: {"attributes": {"unit_of_measurement": "kW"}}
    )
    monkeypatch.setattr(
        pipeline, "_read_audit", lambda: pd.DataFrame(index=pd.DatetimeIndex([], tz="UTC"))
    )

    def fetch(start, end, ids):
        assert ids == ["sensor.one", "sensor.two"]
        assert end - start == pd.Timedelta(days=365)
        assert end.minute == 0
        return {}

    monkeypatch.setattr(pipeline, "fetch_statistics", fetch)
    assert pipeline.shading_map()["status"] == "empty"
    monkeypatch.setattr(
        pipeline, "ha_get", lambda *a, **kw: {"attributes": {"unit_of_measurement": "V"}}
    )
    assert pipeline.shading_map()["status"] == "unit"


def test_shade_hours_show_local_deficits_only():
    rows = pd.DataFrame({
        "date": [1, 2, 3, 4, 5, 6],
        "az": 90,
        "el": 40,
        "hour": [8, 9, 8, 9, 8, 10],
        "loss": [0.3, 0.4, 0.25, 0.5, 0.4, 0.05],
    })
    sector = shading.cells(rows)[0]
    assert sector["suspect"]
    assert sector["hit_hours"] == [8, 9]
