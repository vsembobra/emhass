"""Solcast reaches the plan only as a blend the add-on's own log has proven."""

import sys
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import learning  # noqa: E402
import pipeline  # noqa: E402
import solcast_blend  # noqa: E402

from tests.test_addon_pipeline_run import fake_site  # noqa: E402, F401

NOW = datetime(2026, 12, 9, 10, 20, tzinfo=UTC)
BAND = (np.array([1.0, 1.0]), np.array([2.0, 2.0]), np.array([3.0, 3.0]))


def test_the_band_moves_towards_solcast_by_the_weight():
    block = {"p10": [3.0, 3.0], "p50": [4.0, 4.0], "p90": [5.0, 5.0]}
    out = solcast_blend.blend(*BAND, block, 0.25)
    assert [v.tolist() for v in out] == [[1.5, 1.5], [2.5, 2.5], [3.5, 3.5]]


def test_hours_solcast_does_not_cover_stay_ours():
    block = {"p10": [3.0, None], "p50": [4.0, 4.0], "p90": [5.0, 5.0]}
    out = solcast_blend.blend(*BAND, block, 0.5)
    assert [v.tolist() for v in out] == [[2.0, 1.0], [3.0, 2.0], [4.0, 3.0]]


def test_no_solcast_or_no_weight_leaves_the_band_ours():
    block = {"p10": [3.0, 3.0], "p50": [4.0, 4.0], "p90": [5.0, 5.0]}
    for out in (
        solcast_blend.blend(*BAND, None, 0.5),
        solcast_blend.blend(*BAND, block, 0.0),
        solcast_blend.blend(*BAND, {"p50": [4.0, 4.0]}, 0.5),  # a broken block
        solcast_blend.blend(*BAND, {k: [4.0] for k in ("p10", "p50", "p90")}, 0.5),  # other length
    ):
        assert [v.tolist() for v in out] == [v.tolist() for v in BAND]


def _rows(days, solcast_error, seed=1):
    """Daylight hours: ours is off by a steady 0.8 kW, Solcast by noise of the
    given size around the truth."""
    rng = np.random.default_rng(seed)
    rows = []
    for day in range(days):
        for hour in range(9, 15):
            start = (
                pd.Timestamp(NOW).floor("D")
                - pd.Timedelta(days=days - day)
                + pd.Timedelta(hours=hour)
            )
            actual = 2.0 + rng.normal(0, 0.3)
            theirs = max(0.0, actual + rng.normal(0, solcast_error))
            rows.append(
                {
                    "start": start,
                    "ours_p10": 2.3, "ours_p50": 2.8, "ours_p90": 3.3,
                    "solcast_p10": max(0.0, theirs - 0.5), "solcast_p50": theirs,
                    "solcast_p90": theirs + 0.5,
                    "actual": actual,
                }
            )  # fmt: skip
    return pd.DataFrame(rows)


def test_too_few_days_keep_collecting_and_change_nothing():
    model = solcast_blend.fit(_rows(5, solcast_error=0.1))
    assert (model["status"], model["weight"], model["days"]) == ("collecting", 0.0, 5)


def test_a_more_accurate_solcast_switches_the_blend_on():
    model = solcast_blend.fit(_rows(10, solcast_error=0.1))
    assert model["status"] == "on"
    assert model["weight"] > 0
    assert model["gain"] >= solcast_blend.MIN_GAIN


def test_a_worse_solcast_stays_out_of_the_plan():
    model = solcast_blend.fit(_rows(10, solcast_error=3.0))
    assert (model["status"], model["weight"]) == ("off", 0.0)


def _entry(issue, method="model", solcast=True):
    starts = pd.date_range(issue, periods=3, freq="h")
    entry = learning.log_entry(
        issue, starts, ([0.4] * 3,) * 3, "model", ([1.0] * 3, [2.0] * 3, [3.0] * 3), method
    )
    if solcast:
        entry["solcast"] = {"p10": [1.5, None, 1.5], "p50": [2.5] * 3, "p90": [3.5] * 3}
    return entry


def test_pairs_need_both_forecasts_and_a_measured_hour():
    issue = pd.Timestamp("2026-12-08 10:00", tz=UTC)
    actual = pd.Series([2.2, 2.4], index=pd.DatetimeIndex([issue, issue + pd.Timedelta(hours=1)]))
    log = [_entry(issue), _entry(issue, method="fallback"), _entry(issue, solcast=False)]
    since = issue - pd.Timedelta(days=1)
    assert len(solcast_blend.pairs(log, actual, since, "fallback")) == 1
    rows = solcast_blend.pairs(log, actual, since)
    # One model entry counts; its second hour has no Solcast P10, its third no actual.
    assert rows["start"].tolist() == [issue]
    assert rows.iloc[0][["ours_p50", "solcast_p50", "actual"]].tolist() == [2.0, 2.5, 2.2]


def test_a_run_without_solcast_is_untouched(fake_site):  # noqa: F811
    report = pipeline.run()
    [entry] = learning.read_forecast_log(fake_site["data"] / "forecast_log.jsonl")
    assert "solcast" not in entry["pv_stages"]
    assert report["data"]["self_learning"]["pv_solcast"] is None


def test_a_run_with_solcast_collects_before_it_blends(fake_site, monkeypatch):  # noqa: F811
    plain = pipeline.run()
    fake_site["setup"](solcast_api_key="key", solcast_rooftop_id="roof")
    hours = len(plain["hourly"]["pv_p50_kw"])

    def shadow(opts, starts, now=None, fetch=None):
        return {q: [9.0] * len(starts) for q in ("p10", "p50", "p90")}

    monkeypatch.setattr(pipeline, "solcast_shadow", shadow)
    report = pipeline.run()
    learned = report["data"]["self_learning"]["pv_solcast"]
    assert (learned["status"], learned["weight"], learned["available"]) == ("collecting", 0.0, True)
    entry = learning.read_forecast_log(fake_site["data"] / "forecast_log.jsonl")[-1]
    assert entry["pv_stages"]["solcast"] == {"on": False}
    assert entry["solcast"]["p50"][0] == 9.0
    assert report["hourly"]["pv_p50_kw"][:hours] == plain["hourly"]["pv_p50_kw"]


def test_a_proven_blend_reaches_the_plan(fake_site, monkeypatch):  # noqa: F811
    plain = pipeline.run()
    fake_site["setup"](solcast_api_key="key", solcast_rooftop_id="roof")
    monkeypatch.setattr(
        pipeline,
        "solcast_shadow",
        lambda opts, starts, now=None, fetch=None: {
            q: [9.0] * len(starts) for q in ("p10", "p50", "p90")
        },
    )
    monkeypatch.setattr(
        solcast_blend,
        "learn",
        lambda *args: {
            "status": "on",
            "weight": 0.5,
            "gain": 0.1,
            "days": 9,
            "min_days": 7,
        },
    )
    report = pipeline.run()
    entry = learning.read_forecast_log(fake_site["data"] / "forecast_log.jsonl")[-1]
    assert entry["pv_stages"]["solcast"]["on"] is True
    raw = entry["pv"]["p50"]
    # The log rounds the input to 4 decimals and the blended result to 3 independently.
    np.testing.assert_allclose(entry["pv_stages"]["solcast"]["p50"], np.array(raw) * 0.5 + 4.5,
                               rtol=0, atol=0.0005251)
    assert sum(report["hourly"]["pv_p50_kw"]) > sum(plain["hourly"]["pv_p50_kw"])
    assert any("Solcast" in line for line in report["notification"].splitlines())


def _day_rows(gains_by_day):
    """Ten daylight hours a day; Solcast's P50 beats ours by the day's gain
    (ours is 1 kW off, Solcast 1 - gain off)."""
    rows = []
    for day, gain in enumerate(gains_by_day):
        for hour in range(8, 18):
            start = pd.Timestamp("2026-06-01", tz=UTC) + pd.Timedelta(days=day, hours=hour)
            ours, theirs = 3.0, 3.0 - gain
            rows.append(
                {
                    "start": start, "actual": 2.0,
                    "ours_p10": ours - 0.5, "ours_p50": ours, "ours_p90": ours + 0.5,
                    "solcast_p10": theirs - 0.5, "solcast_p50": theirs, "solcast_p90": theirs + 0.5,
                }
            )  # fmt: skip
    return pd.DataFrame(rows)


def test_one_lucky_day_does_not_switch_the_blend_on():
    """Ten hours of one day are one piece of evidence, not ten: a test on
    hours took such a day for a steady gain."""
    lucky = _day_rows([0.5] * 5 + [1.0, 0.0, 0.0, 0.0, 0.0])
    model = solcast_blend.fit(lucky)
    assert model["weight_tested"] > 0 and model["gain"] >= solcast_blend.MIN_GAIN
    assert (model["status"], model["weight"]) == ("off", 0.0)
    steady = solcast_blend.fit(_day_rows([0.5] * 5 + [0.5, 0.4, 0.6, 0.5, 0.4]))
    assert steady["status"] == "on"


def test_a_blend_in_force_stays_while_it_is_not_worse():
    lucky = _day_rows([0.5] * 5 + [1.0, 0.0, 0.0, 0.0, 0.0])
    assert solcast_blend.fit(lucky, was_on=True)["status"] == "on"
    worse = _day_rows([0.5] * 5 + [-0.5] * 5)
    assert solcast_blend.fit(worse, was_on=True)["status"] == "off"


def test_days_are_counted_in_the_site_time_zone():
    """Sydney's daylight straddles the UTC midnight: six solar days looked
    like seven and brought the verdict a day early."""
    rows = _day_rows([0.5] * 6)
    rows["start"] = rows["start"] + pd.Timedelta(hours=14)  # 22:00-07:00 UTC
    assert solcast_blend.fit(rows)["status"] != "collecting"
    assert solcast_blend.fit(rows, ZoneInfo("Australia/Sydney"))["status"] == "collecting"


def test_without_weather_the_zero_solar_assumption_stays(fake_site, monkeypatch):  # noqa: F811
    fake_site["setup"](solcast_api_key="key", solcast_rooftop_id="roof")

    def no_weather(site):
        raise OSError("no route to open-meteo")

    monkeypatch.setattr(pipeline, "archive_weather", no_weather)
    monkeypatch.setattr(
        pipeline,
        "solcast_shadow",
        lambda opts, starts, now=None, fetch=None: {
            q: [9.0] * len(starts) for q in ("p10", "p50", "p90")
        },
    )
    monkeypatch.setattr(solcast_blend, "learn", lambda *args: {"status": "on", "weight": 1.0})
    report = pipeline.run()
    entry = learning.read_forecast_log(fake_site["data"] / "forecast_log.jsonl")[-1]
    assert "solcast" not in entry["pv_stages"]
    assert report["data"]["self_learning"]["pv_solcast"] is None
    assert sum(report["hourly"]["pv_p50_kw"]) == 0


def test_early_trial_needs_separate_days_and_cannot_raise_the_plan():
    rows = _day_rows([.8, .6, .7])
    assert solcast_blend.early_trial(rows, UTC)["weight"] == .5
    assert solcast_blend.early_trial(pd.concat([rows.iloc[:10]] * 8), UTC) is None
    assert solcast_blend.early_trial(_day_rows([.6, .5, -.9]), UTC) is None
    assert solcast_blend.early_trial(_day_rows([.5] * 3).assign(actual=4.), UTC) is None
    block = {"p10": [.2, 3.], "p50": [1., 4.], "p90": [2., 6.]}
    lo, mid, hi = solcast_blend.blend(*BAND, block, .5, early=True)
    assert mid.tolist() == [1.5, 2.]
    assert (lo <= mid).all() and (mid <= hi).all() and (hi <= BAND[2]).all()


def test_solcast_trial_rejects_stale_and_future_downloads():
    for hours, valid in [(1, True), (14, False), (-1, False)]:
        block = {"fetched_utc": (pd.Timestamp(NOW) - pd.Timedelta(hours=hours)).isoformat()}
        assert solcast_blend.fresh(block, NOW) == valid
    assert not solcast_blend.fresh({}, NOW)


def test_early_solcast_requires_recent_complete_days_and_matching_method():
    rows = _day_rows([.5] * 3)
    audit = rows.set_index("start").assign(pv_filter="keep", solar_elevation_deg=30., pv_measured_kw=2.)
    log = []
    for _, chunk in rows.groupby(rows.start.dt.day):
        issue = chunk.start.min() - pd.Timedelta(hours=2)
        log.append({
            "issue_utc": issue.isoformat(),
            "starts_utc": [t.isoformat() for t in chunk.start],
            "pv": {"method": "fallback", **{k: chunk["ours_" + k].tolist() for k in solcast_blend.KEYS}},
            "solcast": {"fetched_utc": issue.isoformat(),
                        **{k: chunk["solcast_" + k].tolist() for k in solcast_blend.KEYS}},
        })
    now = pd.Timestamp("2026-06-04", tz=UTC)
    assert solcast_blend.learn(log, audit, now, "fallback")["early"]
    assert solcast_blend.learn(log, audit, now, "model")["weight"] == 0
    assert solcast_blend.learn(log, audit, now - pd.Timedelta(hours=1), "fallback")["weight"] == 0
    log[0]["solcast"]["fetched_utc"] = (now - pd.Timedelta(days=7)).isoformat()
    assert solcast_blend.learn(log, audit, now, "fallback")["weight"] == 0
