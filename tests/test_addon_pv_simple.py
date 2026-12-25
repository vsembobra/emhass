"""The plain Auto + ECMWF average is logged for comparison and never planned on."""

import sys
from pathlib import Path

import pandas as pd
import pytest
import time_machine

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon_emhass_shadow" / "tools"))
import pv_replay as lab  # noqa: E402

from tests.test_addon_pipeline_run import fake_site  # noqa: E402,F401

p = lab.p
pv = lab.pv_lab


@pytest.fixture
def station(fake_site, monkeypatch):  # noqa: F811
    opts = fake_site["setup"](open_meteo_model="auto")

    class Bundle:
        geometry = p.site_pv_geometry(opts)

        def predict(self, frame):
            return pd.DataFrame(
                {"pv_p10_kw": 0.2, "pv_p50_kw": 1.0, "pv_p90_kw": 5.0}, index=frame.index
            )

    monkeypatch.setattr(p.PvQuantileBundle, "load", lambda path: Bundle())
    monkeypatch.setattr(
        p, "_ecmwf_curve", lambda folder, frame, *args: None if frame is None else [3.0] * len(frame)
    )
    return fake_site


def rows(station):
    return lab.learning.read_forecast_log(station["data"] / "forecast_log.jsonl")


def test_average_is_logged(station):
    report = p.run()
    [row] = rows(station)
    assert row["simple_kw"] == [2.0] * len(row["starts_utc"])
    assert report["data"]["pv_sources"]["simple"]["kwh"] == 48


def test_average_never_changes_the_plan(station, monkeypatch):
    def plan(value):
        monkeypatch.setattr(p, "_simple_curve", value)
        with time_machine.travel("2026-12-25T00:00:00Z", tick=False):
            report = p.run()
        row = rows(station)[-1]
        p.data_store.write_text(station["data"] / "forecast_log.jsonl", "")
        return (row["pv_p10_used"], row["pv_p50_used"], row["pv_p90_used"]), report["advisory"]

    def broken(*args):
        raise RuntimeError("no curve")

    assert plan(lambda *args: [50.0] * 48) == plan(broken)


def test_failed_download_still_averages_saved_ecmwf(station, monkeypatch):
    weather = p.archive_weather
    start = pd.Timestamp("2026-12-25T00:00Z")
    with time_machine.travel("2026-12-25T00:00:00Z", tick=False):
        p.run()
        site = p.options()
        frame = weather(site)[0]
        payload = {"hourly": {"time": [int(t.timestamp()) for t in frame.index],
                              **{k: frame[k].tolist() for k in frame}}}
        p.data_store.write_json(p.DATA / "comparison_ecmwf.json",
                                {"key": [start.strftime("%Y%m%d%H"), site["latitude"], site["longitude"]],
                                 "payload": payload})
    monkeypatch.setattr(p, "archive_weather", lambda site: (*weather(site)[:2], True))
    with time_machine.travel("2026-12-25T03:00:00Z", tick=False):
        p.run()
    fresh, stale = rows(station)
    assert stale["pv_trace"]["stale"] is True
    assert stale["simple_kw"][5] == fresh["simple_kw"][5] == 2.0


def test_saved_ecmwf_from_another_place_is_ignored(station):
    site = {"latitude": 45.0, "longitude": 34.0}
    p.data_store.write_json(p.DATA / "comparison_ecmwf.json", {"key": ["2026122500", 50.0, 34.0], "payload": {}})
    assert p._saved_comparison("ecmwf", site) is None


def test_score_matches_the_same_hours_and_ignores_the_future():
    issue = pd.Timestamp("2026-12-20T00:00Z")
    hours = pd.date_range(issue, periods=24, freq="h")
    row = {
        "issue_utc": issue.isoformat(),
        "starts_utc": [t.isoformat() for t in hours],
        "simple_kw": [None if i == 8 else 2.0 for i in range(24)],
        "pv_p50_used": [1.0] * 24,
    }
    actual = pd.Series(2.5, index=hours)
    # Hours 5-11 are 5-24 h ahead and closed at 12:00, hour 8 has no average.
    score = pv.score_simple([row], actual, issue + pd.Timedelta(hours=12))
    assert score == {"hours": 6, "days": 1, "mae_w": 500, "used_mae_w": 1500}
    assert pv.score_simple([], actual, issue) == {"hours": 0, "days": 0}
