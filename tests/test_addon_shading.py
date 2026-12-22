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


def history(start, days, output):
    hours = pd.date_range(start, periods=24 * days, freq="h", tz="UTC")
    stats = {}
    total = 0
    for i, sensor in enumerate(shading.arrays(site())):
        geom = PvGeometry(45, 0, sensor["tilt_deg"], sensor["azimuth_deg"], sensor["kwp"])
        values = clear_sky_power_kw(geom, hours + pd.Timedelta(minutes=30)).to_numpy()
        if i == 1:
            values = values * output(hours)
        total += values
        stats[sensor["mppt"]] = [
            {"start": t.isoformat(), "mean": float(v * 1000)} for t, v in zip(hours, values)
        ]
    return pd.DataFrame({"pv_filter": "keep", "pv_measured_kw": total}, index=hours), stats


def test_unused_input_then_recurring_full_shade():
    audit, stats = history("2026-06-01", 26, lambda hours: (hours.day >= 17) & (hours.hour != 11))
    # A spurious measurement inconsistent with the station cannot mark startup.
    stats["sensor.two"][8]["mean"] = 3000
    result = shading.analyze(site(), audit, stats, pipeline._stat_hour)
    west = result["arrays"][1]
    assert west["activity"]["first"] == "2026-06-17"
    assert west["activity"]["leading_days"] == 16
    assert west["days"] == 10
    assert {h for c in west["cells"] if c["suspect"] for h in c["hit_hours"]} == {13}
    assert not any(c["suspect"] for c in result["arrays"][0]["cells"])


def test_silent_week_separate_from_short_full_shade_and_missing_data():
    audit, stats = history("2026-06-01", 26, lambda h: (h.day < 5) | (h.day > 18))
    # One entirely missing day cannot itself confirm an outage.
    stats["sensor.two"] = [r for r in stats["sensor.two"] if not r["start"].startswith("2026-06-10")]
    west = shading.analyze(site(), audit, stats, pipeline._stat_hour)["arrays"][1]
    assert west["activity"]["silent"] == [{"first": "2026-06-05", "last": "2026-06-18", "days": 13}]
    assert not any(c["suspect"] for c in west["cells"])
    audit, stats = history("2026-06-01", 12, lambda h: (h.day < 5) | (h.day > 6))
    west = shading.analyze(site(), audit, stats, pipeline._stat_hour)["arrays"][1]
    assert not west["activity"]["silent"]
    assert any(c["hits"] for c in west["cells"])


def test_no_generation_is_not_a_year_of_shade():
    audit, stats = history("2026-06-01", 12, lambda h: 0)
    west = shading.analyze(site(), audit, stats, pipeline._stat_hour)["arrays"][1]
    assert west["activity"]["first"] is None and west["activity"]["leading_days"] == 12
    assert not west["cells"]
    del stats["sensor.two"]
    assert shading.analyze(site(), audit, stats, pipeline._stat_hour)["status"] == "empty"


def test_seasonal_sectors_use_their_own_days():
    summer, first = history("2026-06-10", 12, lambda h: h.hour != 11)
    winter, second = history("2026-12-10", 12, lambda h: 1)
    stats = {k: first[k] + second[k] for k in first}
    west = shading.analyze(site(), pd.concat([summer, winter]), stats, pipeline._stat_hour)["arrays"][1]
    assert any(c["suspect"] for c in west["seasons"]["6"]["cells"])
    assert west["seasons"]["12"]["days"] == 12
    assert not any(c["hits"] for c in west["seasons"]["12"]["cells"])
    assert west["seasons"]["3"]["hours"] == 0
