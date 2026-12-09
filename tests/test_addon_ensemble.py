"""Ensemble spread widens the PV band only once the add-on's own log proves it helps."""

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import data_store  # noqa: E402
import ensemble  # noqa: E402

NOW = datetime(2026, 12, 9, 10, 20, tzinfo=UTC)
SITE = {"latitude": 52.52, "longitude": 13.41}


def _payload(start, values_by_member):
    """Open-Meteo ensemble JSON: control plus members, stamped at hour end."""
    hours = len(values_by_member[0])
    times = pd.date_range(start, periods=hours, freq="h")
    hourly = {"time": [int(t.timestamp()) for t in times], "shortwave_radiation": list(values_by_member[0])}
    for number, values in enumerate(values_by_member[1:], start=1):
        hourly[f"shortwave_radiation_member{number:02d}"] = list(values)
    return {"hourly": hourly}


def test_spread_of_an_hour_reads_the_radiation_stamped_at_its_end():
    start = pd.Timestamp("2026-12-09 10:00", tz=UTC)
    # Stamp 10:00 is the hour 09-10, stamp 11:00 the hour 10-11 (the one planned).
    members = [[0.0, 100.0 + 10 * m] for m in range(11)] + [[0.0, 0.0]]
    spread = ensemble.spread(_payload(start, members), pd.DatetimeIndex([start]))
    values = np.array([100.0 + 10 * m for m in range(11)] + [0.0])
    expected = (np.quantile(values, 0.9) - np.quantile(values, 0.1)) / (values.mean() + ensemble.SPREAD_FLOOR_WM2)
    assert spread[0] == pytest.approx(expected)


def test_no_spread_at_night_or_without_data():
    start = pd.Timestamp("2026-12-09 22:00", tz=UTC)
    night = [[0.0, 3.0]] * 12
    hours = pd.DatetimeIndex([start, start + timedelta(hours=5)])
    spread = ensemble.spread(_payload(start, night), hours)
    assert np.isnan(spread).all()
    assert np.isnan(ensemble.spread(None, hours)).all()


def test_widening_scales_the_half_widths_by_the_relative_spread():
    p10, p50, p90 = np.array([1.0, 1.0, 1.0]), np.array([2.0, 2.0, 2.0]), np.array([3.0, 3.0, 3.0])
    model = {"k": 1.0, "ref": 0.2}
    w10, w50, w90 = ensemble.widen(p10, p50, p90, np.array([0.4, 0.1, np.nan]), model)
    assert w50.tolist() == [2.0, 2.0, 2.0]
    assert w10.tolist() == [0.0, 1.5, 1.0]  # x2, x0.5, unknown: as before
    assert w90.tolist() == [4.0, 2.5, 3.0]


def test_widening_is_bounded_and_never_negative():
    model = {"k": 1.0, "ref": 0.1}
    w10, _, w90 = ensemble.widen(np.array([0.5]), np.array([1.0]), np.array([1.5]), np.array([10.0]), model)
    assert w10[0] == 0.0
    assert w90[0] == pytest.approx(1.0 + 0.5 * ensemble.FACTOR_BOUNDS[1])


def _pairs(days, informative, seed=1):
    """Daylight hours with a fixed input band 1.5/2/2.5 kW.

    Informative: the actual strays far from P50 exactly when the spread is
    high. Otherwise the spread is unrelated to the error.
    """
    rng = np.random.default_rng(seed)
    rows = []
    for day in range(days):
        for hour in range(9, 15):
            start = pd.Timestamp(NOW).floor("D") - pd.Timedelta(days=days - day) + pd.Timedelta(hours=hour)
            spread = rng.choice([0.1, 0.6])
            wide = spread > 0.3 if informative else rng.random() < 0.5
            error = rng.normal(0, 1.2 if wide else 0.1)
            rows.append(
                {
                    "start": start,
                    "before_p10": 1.5,
                    "before_p50": 2.0,
                    "before_p90": 2.5,
                    "spread": spread,
                    "actual": max(0.0, 2.0 + error),
                }
            )
    return pd.DataFrame(rows)


def test_too_few_days_keep_collecting_and_change_nothing():
    model = ensemble.fit(_pairs(5, informative=True))
    assert model["status"] == "collecting"
    assert model["k"] == 0.0
    assert model["days"] == 5


def test_spread_that_predicts_the_error_switches_the_widening_on():
    model = ensemble.fit(_pairs(10, informative=True))
    assert model["status"] == "on"
    assert model["k"] > 0
    assert model["gain"] >= ensemble.MIN_GAIN


def test_spread_unrelated_to_the_error_stays_off():
    model = ensemble.fit(_pairs(10, informative=False))
    assert model["status"] == "off"
    assert model["k"] == 0.0


def test_an_off_model_leaves_the_band_unchanged():
    band = (np.array([1.0]), np.array([2.0]), np.array([3.0]))
    out = ensemble.widen(*band, np.array([0.9]), {"k": 0.0, "ref": 0.2})
    assert [v.tolist() for v in out] == [[1.0], [2.0], [3.0]]


class _Fetch:
    def __init__(self, body=None):
        self.body, self.calls = body, []

    def __call__(self, url):
        self.calls.append(url)
        if self.body is None:
            raise OSError("offline")
        return self.body


def test_a_fresh_download_is_reused_for_three_hours(tmp_path):
    path = tmp_path / ensemble.CACHE_FILE
    body = json.dumps(_payload(NOW, [[1.0]] * 3))
    fetch = _Fetch(body)
    assert ensemble.cached_payload(path, NOW, fetch, SITE)["hourly"]["shortwave_radiation"] == [1.0]
    assert "models=ecmwf_ifs025" in fetch.calls[0]
    ensemble.cached_payload(path, NOW + timedelta(hours=2), fetch, SITE)
    assert len(fetch.calls) == 1
    ensemble.cached_payload(path, NOW + timedelta(hours=3, minutes=1), fetch, SITE)
    assert len(fetch.calls) == 2


def test_offline_falls_back_to_a_recent_download_only(tmp_path):
    path = tmp_path / ensemble.CACHE_FILE
    ensemble.cached_payload(path, NOW, _Fetch(json.dumps(_payload(NOW, [[1.0]]))), SITE)
    offline = _Fetch()
    assert ensemble.cached_payload(path, NOW + timedelta(hours=6), offline, SITE) is not None
    assert ensemble.cached_payload(path, NOW + timedelta(hours=13), offline, SITE) is None
    assert ensemble.cached_payload(tmp_path / "none.json", NOW, offline, SITE) is None


def test_another_site_location_is_downloaded_again(tmp_path):
    path = tmp_path / ensemble.CACHE_FILE
    fetch = _Fetch(json.dumps(_payload(NOW, [[1.0]])))
    ensemble.cached_payload(path, NOW, fetch, SITE)
    moved = {"latitude": 48.0, "longitude": 11.0}
    ensemble.cached_payload(path, NOW + timedelta(minutes=5), fetch, moved)
    assert len(fetch.calls) == 2
    assert data_store.read_json(path)["location"] == moved
    assert ensemble.cached_payload(path, NOW + timedelta(minutes=6), _Fetch(), SITE) is None
