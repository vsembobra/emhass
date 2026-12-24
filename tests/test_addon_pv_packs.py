"""Safe rotation of local Solar Reserve test packs."""

import json
import shutil
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon_emhass_shadow" / "tools"))


def pack(root, day, scale=1, zipped=False):
    path = root / f"solar_reserve_diagnostics_2026-12-{day:02}_1200"
    data = path / "data"
    data.mkdir(parents=True)
    (path / "README.txt").write_text(
        f"Solar Reserve diagnostics\ncreated: 2026-12-{day:02}T12:00:00+00:00\n"
    )
    (data / "options.json").write_text(
        json.dumps(
            {
                "latitude": 10,
                "longitude": 12,
                "time_zone": "UTC",
                "entity_pv_power": "sensor.pv",
                "panel_kwp": 4,
                "panel_tilt_deg": 30,
                "panel_azimuth_deg": 180,
            }
        )
    )
    hours = pd.date_range("2026-10-01", periods=24 * (40 + day), freq="h", tz="UTC")
    frame = pd.DataFrame(
        {
            "start_utc": hours,
            "pv_measured_kw": scale * hours.hour / 10,
            "load_kw": scale * hours.hour / 5,
            "solar_elevation_deg": 30,
            "pv_filter": "keep",
        }
    )
    frame.to_json(data / "hourly_audit.jsonl", orient="records", lines=True, date_format="iso")
    frame.assign(shortwave_radiation_previous_day1=100).to_json(
        data / "weather_previous_day1.jsonl", orient="records", lines=True, date_format="iso"
    )
    if zipped:
        result = Path(shutil.make_archive(str(path), "zip", path))
        shutil.rmtree(path)
        return result
    return path


def test_only_rotates_verified_station_after_success(tmp_path, monkeypatch):
    import pv_packs

    old = pack(tmp_path, 1, zipped=True)
    latest = pack(tmp_path, 2)
    other = pack(tmp_path, 3, scale=2)
    independent = tmp_path / "other.txt"
    independent.write_text("keep")
    seen = []

    def evaluate(case, *args):
        seen.append(Path(case["archive"]))
        return [{"date": case["end"], "clean": True, "actual": 1.0, "forecast": 1.0}], []

    monkeypatch.setattr(pv_packs.suite, "evaluate", evaluate)
    pv_packs.run(tmp_path)
    assert set(seen) == {latest, other}
    assert not old.exists() and latest.exists() and other.exists() and independent.exists()
    assert len(json.loads((tmp_path / "pv-tests" / "cases.json").read_text())) == 2


def test_no_removal_when_new_pack_fails(tmp_path, monkeypatch):
    import pv_packs

    old = pack(tmp_path, 1)
    latest = pack(tmp_path, 2, zipped=True)

    def fail(*args):
        raise ValueError("insufficient data")

    monkeypatch.setattr(pv_packs.suite, "evaluate", fail)
    pv_packs.run(tmp_path)
    assert old.exists() and latest.exists()


def test_bad_zip_and_links_never_replace_a_pack(tmp_path):
    import pv_packs

    old = pack(tmp_path, 1)
    (tmp_path / "solar_reserve_diagnostics_2026-12-02_1200.zip").write_bytes(b"broken")
    (tmp_path / "solar_reserve_diagnostics_2026-12-03_1200").symlink_to(old)
    assert [s.path for s in pv_packs.discover(tmp_path)] == [old]


def test_equal_time_distinct_content_is_preserved(tmp_path):
    import pv_packs

    path = pack(tmp_path, 1)
    shutil.make_archive(str(path), "zip", path)
    (path / "extra.txt").write_text("unique")
    with pytest.raises(ValueError, match="ambiguous"):
        pv_packs.groups(pv_packs.discover(tmp_path))


def test_matching_load_alone_cannot_overrule_different_pv(tmp_path):
    import pv_packs

    a = pv_packs.inspect_pack(pack(tmp_path, 1))
    b = pv_packs.inspect_pack(pack(tmp_path, 2))
    b.audit["pv_measured_kw"] *= 2
    assert not pv_packs.same_site(a, b)


def test_summary_reports_v3_exposure_on_paired_clean_days():
    import pv_packs

    series = [
        {"clean": True, "actual": 1, "forecast": 2, "v3_kwh": 1, "v3_hours": 0, "fixed_kwh": 1},
        {"clean": True, "actual": 2, "forecast": 2, "v3_kwh": 3, "v3_hours": 5, "fixed_kwh": 2},
        {"clean": False, "actual": 9, "forecast": 2, "v3_kwh": 1, "v3_hours": 5, "fixed_kwh": 1},
    ]
    result = pv_packs.summary(series)
    assert result["v3_days"] == 1 and result["compared_days"] == 2
    assert result["mae_kwh"]["v3_kwh"] == 0.5


def test_hourly_comparison_survives_no_clean_days():
    import pv_packs

    rows = [
        {"clean": False, "actual": 7., "forecast": 5., "exact_hours": 2, "abs_error_kwh": 1.,
             "limited_hours": 2, "limited_min_kwh": 2.},
        {"clean": False, "actual": 3., "forecast": 4., "exact_hours": 1, "abs_error_kwh": 2.,
             "limited_hours": 1, "limited_min_kwh": 0.},
    ]
    stats = pv_packs.summary(rows)
    assert stats["mae_kwh"] == {} and stats["compared_days"] == 0
    assert stats["exact_hours"] == 3 and stats["hourly_mae_kw"] == 1.
    assert stats["limited_min_kwh"] == 2.
    json.dumps(stats, allow_nan=False)


def test_startup_pack_is_scored_even_before_the_first_model(tmp_path):
    import pv_packs

    path = pack(tmp_path, 1)
    data = path / "data"
    hours = pd.date_range("2026-11-28", periods=73, tz="UTC", freq="h")
    pd.DataFrame({
        "start_utc": hours,
        "pv_measured_kw": 1.,
        "pv_filter": ["keep" if x.hour in (10, 11) else "possible_curtailment" for x in hours],
        "solar_elevation_deg": 30.,
    }).to_json(data / "hourly_audit.jsonl", orient="records", lines=True, date_format="iso")
    pd.DataFrame({"start_utc": hours, "cloud_cover_previous_day1": 45.,
                  "shortwave_radiation_previous_day1": 200.}).to_json(
        data / "weather_previous_day1.jsonl", orient="records", lines=True, date_format="iso"
    )
    [case] = pv_packs.run(tmp_path, keep=True)
    stats = json.loads((tmp_path / "pv-tests/summary.json").read_text())[case["period"]]
    assert stats["method"] == "fallback" and stats["exact_hours"] == 6
    assert stats["limited_hours"] > 0 and stats["compared_days"] == 0
