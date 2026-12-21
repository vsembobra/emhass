"""Weather weights are chosen before the scored day begins."""

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon_emhass_shadow" / "tools"))
import weather_ensemble_lab as lab  # noqa: E402


def test_weights_match_on_prior_hours_and_do_not_double_count_icon():
    t = pd.date_range("2026-01-01", periods=24 * 10, tz="UTC", freq="h")
    rows = pd.DataFrame(
        {"date": t.date, "auto": 2.0, "icon": 2.0, "gfs": 4.0, "ecmwf": 3.0, "target": 4.0}, index=t
    )
    sources = ["auto", "icon", "gfs", "ecmwf"]
    fc = lab.blend(rows, sources)
    assert fc.iloc[0] == pytest.approx(3)
    assert fc.iloc[-1] > 3.9
    rows.loc[t[-25] :, "target"] = 2.0
    pd.testing.assert_series_equal(fc, lab.blend(rows, sources))
    rows.loc[: t[-25], "gfs"] = float("nan")
    assert lab.blend(rows, sources).iloc[-1] == pytest.approx(3)


def test_daily_score_excludes_incomplete_days(tmp_path):
    t = pd.date_range("2026-01-01", periods=48, tz="UTC", freq="h")
    rows = pd.DataFrame(
        {
            "date": t.date,
            "hour": t.hour,
            "active": True,
            "valid": True,
            "actual": 1.0,
            "V3": 2.0,
            "target": 1.0,
            "gfs": 3.0,
            "auto": 1.0,
        },
        index=t,
    )
    rows.loc[t[30], "auto"] = float("nan")
    lab.score(rows, ["auto", "gfs"], tmp_path)
    assert pd.read_csv(tmp_path / "days.csv").date.tolist() == ["2026-01-01"]
