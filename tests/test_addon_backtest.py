"""The PV forecast backtest: same weeks, same scoring, old code against new."""

import io
import json
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))
sys.path.insert(0, str(ADDON / "tools"))

import backtest  # noqa: E402

from emhass.pv_quantiles import PvGeometry, clear_sky_power_kw  # noqa: E402


def test_windows_are_whole_local_weeks_before_the_last_partial_day():
    last = pd.Timestamp("2026-11-03 10:00", tz="UTC")  # a partial day, not scored
    wins = backtest.windows(last, "Europe/Berlin", 2, 7)
    berlin = [(s.tz_convert("Europe/Berlin"), e.tz_convert("Europe/Berlin")) for s, e in wins]
    assert [(s.strftime("%m-%d %H"), e.strftime("%m-%d %H")) for s, e in berlin] == [
        ("10-20 00", "10-27 00"),
        ("10-27 00", "11-03 00"),
    ]
    # The first week holds the fall-back day (Oct 25): 7 local days, 169 hours.
    assert [e - s for s, e in wins] == [pd.Timedelta(hours=169), pd.Timedelta(hours=168)]


def test_scores_use_clean_hours_and_whole_days():
    index = pd.date_range("2026-06-01", periods=48, freq="h", tz="UTC")
    actual = np.where(index.hour.isin(range(8, 16)), 2.0, 0.0)
    frame = pd.DataFrame(
        {"actual": actual, "p10": actual * 0.5, "p50": actual + 0.5, "p90": actual * 2},
        index=index,
    )
    frame["exact"] = True
    frame["throttled"] = False
    frame.loc[index[10], ["exact", "throttled"]] = [False, True]  # a throttled hour
    frame.loc[index[3], "exact"] = False  # not a target, not throttled (e.g. night filter)
    frame.loc[index[30:], "actual"] = np.nan  # the second day is incomplete
    s = backtest.score(frame, "UTC")
    assert s["hours"] == 28 and s["throttled_hours"] == 1
    # The only whole day had a throttled hour: no clean day to judge kWh on.
    assert s["clean_days"] == 0 and s["clean_daily_mae_kwh"] is None
    assert s["mae_kw"] == pytest.approx(0.5) and s["bias_kw"] == pytest.approx(0.5)
    assert s["days"] == 1 and s["actual_kwh"] == pytest.approx(16.0)
    assert s["forecast_kwh"] == pytest.approx(28.0) and s["daily_mae_kwh"] == pytest.approx(12.0)
    # Night: 0 within [0, 0]; day: 2.0 within [1, 4]; both inside the band.
    assert s["coverage_pct"] == pytest.approx(100.0)
    assert s["pinball"] > 0


def test_empty_scores_are_none_not_errors():
    frame = pd.DataFrame(
        columns=["actual", "p10", "p50", "p90", "exact", "throttled"],
        index=pd.DatetimeIndex([], tz="UTC"),
    )
    s = backtest.score(frame, "UTC")
    assert s["hours"] == 0 and s["mae_kw"] is None and s["days"] == 0 and s["clean_days"] == 0


def test_a_zip_is_unpacked_to_its_data_folder(tmp_path):
    blob = io.BytesIO()
    with zipfile.ZipFile(blob, "w") as z:
        z.writestr("README.txt", "x")
        z.writestr("data/options.json", "{}")
    path = tmp_path / "a.zip"
    path.write_bytes(blob.getvalue())
    with backtest.open_archive(path) as data:
        assert (data / "options.json").read_text() == "{}"
    assert not data.exists()  # cleaned up


def test_a_zip_cannot_write_outside_its_folder(tmp_path):
    blob = io.BytesIO()
    with zipfile.ZipFile(blob, "w") as z:
        z.writestr("../escape.txt", "x")
    path = tmp_path / "a.zip"
    path.write_bytes(blob.getvalue())
    with pytest.raises(ValueError):
        with backtest.open_archive(path):
            pass
    assert not (tmp_path / "escape.txt").exists()


GEOMETRY = PvGeometry(48.0, 11.0, 30.0, 180.0, 5.0)


def _site(tmp_path, days=70):
    """A small archive: clear and cloudy days, weather that knew which."""
    index = pd.date_range("2026-05-01", periods=24 * days, freq="h", tz="UTC")
    rng = np.random.default_rng(1)
    clear = np.repeat(rng.uniform(0.2, 1.0, days), 24)
    clearsky = clear_sky_power_kw(GEOMETRY, index + pd.Timedelta(minutes=30)).to_numpy()
    audit = [
        {
            "start_utc": t.isoformat(),
            "pv_measured_kw": round(float(0.8 * c * k), 3),
            "pv_filter": "keep" if k > 0.05 else "outside_daylight",
            "soc_mean": 0.5,
            "export_kwh": 0.0,
            "battery_power_kw_raw_sign": -1.0,
            "grid_power_kw_raw_sign": 0.0,
        }
        for t, c, k in zip(index, clear, clearsky, strict=True)
    ]
    (tmp_path / "hourly_audit.jsonl").write_text("\n".join(json.dumps(r) for r in audit) + "\n")
    stamps = index.append(index[-1:] + pd.Timedelta(hours=1))
    clear_w = np.append(clear, clear[-1])
    weather = [
        {
            "start_utc": t.isoformat(),
            "shortwave_radiation_previous_day1": 800.0 * c,
            "direct_normal_irradiance_previous_day1": 700.0 * c,
            "diffuse_radiation_previous_day1": 100.0,
            "cloud_cover_previous_day1": 100.0 * (1 - c),
            "temperature_2m_previous_day1": 15.0,
        }
        for t, c in zip(stamps, clear_w, strict=True)
    ]
    (tmp_path / "weather_previous_day1.jsonl").write_text("\n".join(json.dumps(r) for r in weather) + "\n")
    (tmp_path / "options.json").write_text(
        json.dumps(
            {
                "latitude": 48.0,
                "longitude": 11.0,
                "time_zone": "UTC",
                "panel_kwp": 5.0,
                "panel_tilt_deg": 30.0,
                "panel_azimuth_deg": 180.0,
                "max_charge_kw": 5.0,
            }
        )
    )
    return tmp_path


def test_a_replay_scores_the_model_on_unseen_weeks(tmp_path):
    data = _site(tmp_path)
    result = backtest.run(data, n_windows=2, days=7)
    assert len(result["windows"]) == 2
    for window in result["windows"]:
        replay = window["replay"]
        assert replay["hours"] > 50 and replay["mae_kw"] is not None
        assert window["logged"]["hours"] == 0  # no forecast log in this archive
    assert result["total"]["replay"]["days"] == 14
    text = json.dumps(result)
    assert "latitude" not in text and "longitude" not in text


def test_predictions_never_see_the_week_they_forecast(tmp_path, monkeypatch):
    data = _site(tmp_path)
    seen = []
    real = backtest._train

    def spy(modules, audit, *args):
        seen.append(audit.index[-1])
        return real(modules, audit, *args)

    monkeypatch.setattr(backtest, "_train", spy)
    result = backtest.run(data, n_windows=1, days=7)
    start = pd.Timestamp(result["windows"][0]["start_utc"])
    assert seen and max(seen) < start


def test_hours_without_archived_weather_are_not_scored(tmp_path):
    # The day-ahead history trails the audit by a day or two: a model fed no
    # weather made up a forecast there, and the last week looked far off.
    data = _site(tmp_path)
    path = data / "weather_previous_day1.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    path.write_text("\n".join(json.dumps(r) for r in rows[: -48]) + "\n")
    result = backtest.run(data, n_windows=1, days=7)
    replay = result["windows"][0]["replay"]
    assert replay["days"] == 5  # the last two days had no forecast weather
