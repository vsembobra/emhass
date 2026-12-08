"""Short-range PV correction from the latest measured hours (nowcast)."""

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import learning  # noqa: E402

NOW = datetime(2026, 6, 10, 12, 20, tzinfo=UTC)
HOUR = pd.Timestamp(NOW).floor("h")


def _log(p50=2.0, issue=NOW - timedelta(hours=4), extra=None):
    """One run issued four hours ago forecasting a flat P50 for the day."""
    starts = pd.date_range(pd.Timestamp(issue).floor("h"), periods=24, freq="h")
    flat = np.full(24, p50)
    entry = learning.log_entry(
        issue, starts, (flat, flat, flat), "model", (flat * 0.5, flat, flat * 1.5), "model"
    )
    entry.update(extra or {})
    return [entry]


def _audit(pv=1.0, curtailed=False, elevation=40.0, now=NOW):
    hour = pd.Timestamp(now).floor("h")
    index = pd.date_range(hour - pd.Timedelta(hours=6), hour - pd.Timedelta(hours=1), freq="h")
    return pd.DataFrame(
        {
            "pv_measured_kw": pv,
            "pv_filter": "possible_curtailment" if curtailed else "keep",
            "possible_pv_curtailment": curtailed,
            "solar_elevation_deg": elevation,
        },
        index=index,
    )


def test_cloud_the_forecast_missed_lowers_the_next_hours():
    nowcast = learning.nowcast_measure(_log(p50=2.0), _audit(pv=1.0), NOW)
    assert nowcast["ratio"] == 0.5
    assert nowcast["hours_utc"] == [
        (HOUR - pd.Timedelta(hours=2)).isoformat(),
        (HOUR - pd.Timedelta(hours=1)).isoformat(),
    ]


def test_curtailed_hours_are_not_measured():
    # The inverter throttled PV: measured output is below what the array could give.
    assert learning.nowcast_measure(_log(p50=2.0), _audit(pv=1.0, curtailed=True), NOW) is None


def test_night_and_dawn_hours_are_not_measured():
    assert learning.nowcast_measure(_log(p50=2.0), _audit(pv=1.0, elevation=5.0), NOW) is None


def test_a_forecast_too_small_to_compare_is_not_measured():
    assert learning.nowcast_measure(_log(p50=0.05), _audit(pv=0.01), NOW) is None


def test_the_ratio_is_bounded():
    assert learning.nowcast_measure(_log(p50=2.0), _audit(pv=0.0), NOW)["ratio"] == 0.2
    assert learning.nowcast_measure(_log(p50=1.0), _audit(pv=5.0), NOW)["ratio"] == 1.5


def test_measured_against_the_forecast_before_any_earlier_nowcast():
    # The logged plan already carried an earlier nowcast; the new one must not compound it.
    log = _log(p50=2.0, extra={"pv_p50_before_nowcast": [4.0] * 24, "pv_p50_used": [1.0] * 24})
    assert learning.nowcast_measure(log, _audit(pv=1.0), NOW)["ratio"] == 0.25


def test_a_forecast_issued_after_the_hour_began_is_not_used():
    # Issued at 11:20: hour 11 is in its horizon but had already begun; hour 10 is not.
    assert learning.nowcast_measure(_log(issue=NOW - timedelta(hours=1)), _audit(pv=1.0), NOW) is None


def test_the_correction_fades_over_four_hours_from_the_measurement():
    nowcast = {"measured_utc": NOW.isoformat(), "ratio": 0.5}
    starts = pd.date_range(HOUR, periods=6, freq="h")
    flat = np.full(6, 2.0)
    p10, p50, p90 = learning.apply_nowcast(nowcast, flat * 0.5, flat, flat * 1.5, starts)
    assert p50.tolist() == [1.0, 1.25, 1.5, 1.75, 2.0, 2.0]
    assert p10.tolist() == [0.5, 0.625, 0.75, 0.875, 1.0, 1.0]
    assert p90.tolist() == [1.5, 1.875, 2.25, 2.625, 3.0, 3.0]


def test_a_reused_measurement_keeps_fading_from_when_it_was_taken():
    nowcast = {"measured_utc": (NOW - timedelta(hours=2)).isoformat(), "ratio": 0.5}
    starts = pd.date_range(HOUR, periods=3, freq="h")
    _, p50, _ = learning.apply_nowcast(nowcast, [2.0] * 3, [2.0] * 3, [2.0] * 3, starts)
    assert p50.tolist() == [1.5, 1.75, 2.0]


def test_no_nowcast_leaves_the_forecast_alone():
    starts = pd.date_range(HOUR, periods=2, freq="h")
    _, p50, _ = learning.apply_nowcast(None, [1.0, 2.0], [1.0, 2.0], [1.0, 2.0], starts)
    assert p50.tolist() == [1.0, 2.0]


def test_measured_at_most_once_in_four_hours(tmp_path):
    path = tmp_path / "pv_nowcast.json"
    first = learning.nowcast_state(path, _log(p50=2.0), _audit(pv=1.0), NOW)
    assert first["ratio"] == 0.5
    # Two hours later the sky cleared, but the stored measurement still stands.
    later = NOW + timedelta(hours=2)
    second = learning.nowcast_state(path, _log(p50=2.0), _audit(pv=2.0, now=later), later)
    assert second == first
    # Four hours after it a new one is taken.
    four = NOW + timedelta(hours=4)
    fresh = learning.nowcast_state(path, _log(p50=2.0), _audit(pv=2.0, now=four), four)
    assert fresh["measured_utc"] == four.isoformat()
    assert fresh["ratio"] == 1.0
    assert json.loads(path.read_text())["measured_utc"] == fresh["measured_utc"]


def test_a_failed_measurement_is_retried_at_the_next_run(tmp_path):
    path = tmp_path / "pv_nowcast.json"
    assert learning.nowcast_state(path, _log(), _audit(curtailed=True), NOW) is None
    assert not path.exists()
    later = NOW + timedelta(hours=2)
    assert learning.nowcast_state(path, _log(), _audit(now=later), later)["ratio"] == 0.5


def test_an_expired_measurement_is_dropped(tmp_path):
    path = tmp_path / "pv_nowcast.json"
    learning.nowcast_state(path, _log(), _audit(), NOW)
    expired = NOW + timedelta(hours=5)
    assert learning.nowcast_state(path, _log(), _audit(curtailed=True, now=expired), expired) is None
