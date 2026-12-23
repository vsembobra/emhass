"""Forecast candidates cannot change a live inverter plan."""

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon_emhass_shadow" / "tools"))
import pv_replay as lab  # noqa: E402

from tests.test_addon_pipeline_run import fake_site  # noqa: E402,F401

pv = lab.pv_lab
p = lab.p


def entry():
    hours = pd.date_range("2026-12-21T06:00Z", periods=24, freq="h")
    return {
        "starts_utc": [t.isoformat() for t in hours],
        "issue_utc": "2026-12-21T05:00:00+00:00",
        "pv": {"p50": [1.0] * 24},
        "shadow_mix": [2.0] * 24,
        "physical_kw": [3.0] * 24,
    }


def test_shadow_uses_only_completed_hours_and_never_exceeds_ceiling():
    row = entry()
    actual = pd.Series([4.0, 6.0, 100.0], index=pd.to_datetime(row["starts_utc"][:3]))
    issue = actual.index[-1]
    recent = pv.recent_mix([row], actual, issue)
    assert recent["actual_kwh"] == 10 and recent["forecast_kwh"] == 4
    scores = pv.weights([row], actual, issue)
    assert scores[(None, True), "physical"] > scores[(None, True), "model"]
    assert pv.weights([row], actual.iloc[:2], issue) == scores
    mix, corrected = pv.predict(row, {}, recent, [3.0] * 24)
    assert mix[0] == 2 and corrected[0] == 3 and corrected[4] == 2
    assert row["pv"]["p50"] == [1.0] * 24


def test_incomplete_sources_cannot_create_false_agreement():
    row = entry()
    row["physical_kw"][0] = None
    assert pv.summary(row, [1] * 24, False)["agreement"] == "unknown"
    row["solcast"] = {"p50": [3] * 24}
    assert pv.summary(row, [1] * 24, False)["agreement"] == "low"
    assert pv.summary(row, [1] * 24, True)["agreement"] == "unknown"


def test_identity_tracks_location_and_geometry_but_not_name():
    opts = {"panel_kwp": 7, "panel_tilt_deg": 26, "panel_azimuth_deg": 195}
    site = {"latitude": 45, "longitude": 34}
    key = p.pv_scope(site, opts, None, "model")
    assert p.pv_scope(site, dict(opts, panel_name="East"), None, "model") == key
    assert p.pv_scope(dict(site, latitude=47), opts, None, "model") != key
    assert p.pv_scope(site, dict(opts, panel_kwp=4), None, "model") != key
    assert p.pv_scope(site, opts, "second", "model") != key


def test_shadow_roundtrip_and_location_change(fake_site, monkeypatch):  # noqa: F811
    seen = []

    def spy(log, *args):
        seen.append(len(log))
        return {}

    monkeypatch.setattr(pv, "weights", spy)
    report = p.run()
    [saved] = lab.learning.read_forecast_log(fake_site["data"] / "forecast_log.jsonl")
    assert report["data"]["pv_sources"]["daily"] == saved["source_summary"]["daily"]
    assert saved["source_summary"]["daily"]["days"] == 0
    assert len(saved["shadow_nowcast"]) == len(saved["starts_utc"])
    assert report["data"]["pv_sources"]["plan"] == pytest.approx(
        sum(saved["pv_p50_used"][:24]), abs=0.02
    )
    p.run()
    fake_site["setup"](latitude=49.8)
    p.run()
    assert seen == [0, 1, 0]


def test_weather_features_include_layers_when_present():
    geometry = p.PvGeometry(45, 34, 26, 195, 7)
    times = pd.date_range("2026-12-21T09:30Z", periods=2, freq="h")
    frame = pd.DataFrame(
        {
            "pv_measured_kw": [0.0, 0.0],
            "poa_forecast_kw": [2.0, 3.0],
            "cloud_cover_pct": [80.0, 85.0],
            "temp_air_c": [6.0, 7.0],
            "cloud_cover_low": [0.0, 70.0],
            "cloud_cover_mid": [30.0, 40.0],
            "cloud_cover_high": [80.0, 15.0],
            "direct_normal_irradiance": [105.0, 90.0],
            "diffuse_radiation": [100.0, 150.0],
        },
        index=times,
    )
    model = pv.WeatherBundle(geometry, 1.2, 0.1, boosters={})
    features, clear = model._features(frame)
    for key in (
        "cloud_cover_low",
        "cloud_cover_mid",
        "cloud_cover_high",
        "direct_normal_irradiance",
        "diffuse_radiation",
    ):
        assert features[key].equals(frame[key])
    assert (features.sun_fraction == frame.poa_forecast_kw / clear).all()


def test_history_retries_without_unsupported_cloud_layers(monkeypatch):
    import urllib.error
    from io import BytesIO

    requests = []

    def fetch(request, **kwargs):
        requests.append(request.full_url)
        if len(requests) == 1:
            raise urllib.error.HTTPError(request.full_url, 400, "Unsupported field", {}, None)
        return BytesIO(b'{"hourly":{"time":["2026-12-20T09:00"],"cloud_cover_previous_day1":[65]}}')

    monkeypatch.setattr(lab.retrain.urllib.request, "urlopen", fetch)
    day = pd.Timestamp("2026-12-20")
    weather = lab.retrain._fetch_weather_chunk({"latitude": 45, "longitude": 34}, day, day)
    assert "cloud_cover_low_previous_day1" in requests[0]
    assert "cloud_cover_low_previous_day1" not in requests[1]
    assert weather.cloud_cover_previous_day1.tolist() == [65]


def test_selection_is_causal_and_rolls_back():
    hours = pd.date_range("2026-12-01T00:00Z", periods=24 * 10, freq="h")
    actual = pd.Series(2.0, index=hours)
    log = []
    for issue in hours[::24]:
        log.append(
            {
                "issue_utc": issue.isoformat(),
                "starts_utc": [t.isoformat() for t in pd.date_range(issue, periods=24, freq="h")],
                "baseline_kw": [1.0] * 24,
                "shadow_mix": [2.0] * 24,
                "shadow_nowcast": [3.0] * 24,
            }
        )
    early = pv.select(log, actual, hours[24 * 6], "UTC")
    assert early["near"]["model"] == early["ahead"]["model"] == "base"
    picks = pv.select(log, actual, hours[-1], "UTC")
    assert picks["near"]["model"] == picks["ahead"]["model"] == "mix"
    chosen = pv.choose(log[-1], picks, [0.0] * 24, [1.5] * 24)
    assert chosen == [1.0] + [1.5] * 23
    worse = pv.select(log, actual - 1, hours[-1], "UTC")
    assert worse["near"]["model"] == worse["ahead"]["model"] == "base"


@pytest.mark.parametrize(
    ("mode", "normal", "risk"),
    [("resilience", "p10", "p10"), ("balanced", "p50", "p10"), ("economy", "p90", "p50")],
)
def test_night_scenario_respects_owner(mode, normal, risk):
    opts = {"priority_mode": mode, "tariff_enabled": True}
    assert p.policy.night_scenario(opts, 0.8, [0.3], False, "high")["pv"] == normal
    cautious = p.policy.night_scenario(opts, 0.35, [0.3], True, "low")
    assert cautious["pv"] == risk and cautious["load"] == "p50"
    assert (
        p.policy.night_scenario(dict(opts, tariff_enabled=False), 0.35, [0.3], True, "low")["pv"]
        == normal
    )
    assert p.policy.priority(opts)["forecast"]["pv"] == normal


def test_weather_candidate_roundtrip(tmp_path):
    geometry = p.PvGeometry(45, 34, 26, 195, 7)
    times = pd.date_range("2026-12-01T00:00Z", periods=24 * 10, freq="h")
    frame = pd.DataFrame(
        {
            "pv_measured_kw": 1.0,
            "poa_forecast_kw": 2.0,
            "cloud_cover_pct": 30.0,
            "temp_air_c": 10.0,
            "cloud_cover_low": 20.0,
        },
        index=times,
    )
    model = pv.WeatherBundle.fit(frame, geometry, params={"n_jobs": 1, "n_estimators": 3})
    model.save(tmp_path)
    loaded = p.PvQuantileBundle.load(tmp_path)
    assert "sun_fraction" in loaded.features
    pd.testing.assert_frame_equal(model.predict(frame), loaded.predict(frame))
    assert loaded.predict(frame.drop(columns="cloud_cover_low")).notna().all().all()


def test_night_risk_uses_sun_after_cheap_window_begins():
    forecast = {"pv": {"p50": [1.0] * 48}, "physical_kw": [1.0] * 24 + [4.0] * 24}
    assert pv.summary(forecast, [1.0] * 48, False)["agreement"] == "high"
    assert pv.summary(forecast, [1.0] * 48, False, 12)["agreement"] == "low"


def test_priority_controls_live_plan(fake_site, monkeypatch):  # noqa: F811
    fake_site["setup"](tariff_enabled=True, priority_mode="economy")
    monkeypatch.setattr(pv, "summary", lambda *args: {"agreement": "low"})
    result = p.run()
    scenario = result["advisory"]["optimizer"]["night_scenario"]
    assert scenario["pv"] == "p50"
    assert "uncertain" in scenario["risks"]


@pytest.mark.parametrize("provider", ["icon", "auto"])
def test_v3_reaches_live_plan_and_comparison_log(fake_site, monkeypatch, provider):  # noqa: F811
    opts = fake_site["setup"](open_meteo_model=provider)
    if provider == "auto":
        folder = fake_site["data"] / "models" / p.ECMWF_MODEL
        folder.mkdir(parents=True)
        (folder / "bundle.json").write_text("{}")

    class Bundle:
        geometry = p.site_pv_geometry(opts)

        def predict(self, frame):
            return pd.DataFrame(
                {"pv_p10_kw": 0.0, "pv_p50_kw": 1.0, "pv_p90_kw": 3.0}, index=frame.index
            )

    monkeypatch.setattr(p.PvQuantileBundle, "load", lambda path: Bundle())
    real_apply = p.ensemble_v3.apply

    def warmed(log, shadow, actual, reference, lower, upper, site, bounds):
        assert shadow["solcast"] is None
        issue = pd.Timestamp(shadow["issue_utc"])
        prior = []
        for hour in pd.date_range(issue - pd.Timedelta(days=25), issue, freq="h", inclusive="left"):
            prior.append(dict(shadow, issue_utc=hour.isoformat(), starts_utc=[
                t.isoformat() for t in pd.date_range(hour, periods=25, freq="h")
            ]))
        actual = pd.Series(1.8, index=pd.date_range(issue - pd.Timedelta(days=25), issue, freq="h"))
        return real_apply(prior, shadow, actual, reference, lower, upper, site)

    monkeypatch.setattr(p.ensemble_v3, "apply", warmed)
    report = p.run()
    [row] = lab.learning.read_forecast_log(fake_site["data"] / "forecast_log.jsonl")
    assert report["data"]["pv_sources"]["v3"]["ahead"]["active"] == 20
    if provider == "auto":
        mix = report["data"]["pv_sources"]["v3"]["ahead"]["hybrid"]
        assert mix == {"active": 20, "weight": 0.5, "compared": 0}
        assert row["pv_p50_used"][1:25] == pytest.approx(
            [(v + 1) / 2 for v in row["v3_kw"][1:25]], abs=0.00051
        )
    else:
        assert "ecmwf_kw" not in row
    assert row["v3_reference_kw"][1:25] == row["baseline_kw"][1:25]
    assert row["pv_p50_used"][1:25] != row["v3_reference_kw"][1:25]
    assert report["data"]["pv_sources"]["plan"] == pytest.approx(
        sum(row["pv_p50_used"][:24]), abs=0.02
    )


def test_upper_calibration_requires_out_of_sample_gain_and_respects_ceiling():
    log = []
    hours = []
    for day in pd.date_range("2026-12-01", periods=11, tz="UTC"):
        targets = pd.date_range(day + pd.Timedelta(hours=8), periods=6, freq="h")
        hours.extend(targets)
        log.append({"issue_utc": day.isoformat(), "starts_utc": [t.isoformat() for t in targets],
                        "baseline_kw": [1]*6, "pv_p90_before_calibration": [2]*6, "pv_p90_used": [3]*6})
    actual = pd.Series(3.0, index=hours)
    upper = [2.0]*6
    for short, recent, expected in [(True, 3, 2), (False, 1, 2), (False, 3, 2.5)]:
        actual.iloc[-24:-6] = recent
        result, info = p.ensemble_v3.calibrate_upper(
            log[-4:] if short else log, log[-1], actual, upper, [2.5]*6
        )
        assert result == [expected]*6
        assert info["hours"] == (18 if short else 60)
        assert info["exceeded"] == 0
        assert upper == [2.0]*6


def test_censored_power_only_rewards_correction_of_proven_shortfalls():
    hours = pd.date_range("2026-12-01", periods=3, tz="UTC")
    frame = pd.DataFrame({"P50": 1., "physical": 2., "cloud": 0., "elevation": 30., "azimuth": 180.,
                              "bound": [False, False, True], "target": [1., 1., 0.5]}, index=hours)
    def predict():
        return p.ensemble_v3.predict(frame, frame.iloc[:1], ["P50", "physical"], hours[-1])[0]
    assert predict() == pytest.approx(1.)
    frame.loc[hours[-1], "target"] = 2.
    assert predict() > 1.


def test_trace_survives_log_roundtrip(fake_site):  # noqa: F811
    p.run()
    [row] = lab.learning.read_forecast_log(fake_site["data"] / "forecast_log.jsonl")
    trace = row["pv_trace"]
    assert trace["arrays"][0]["kwp"] > 0
    assert trace["version"] == row["pv"]["version"]
    assert len(trace["weather"]["temperature_2m"]) == len(row["starts_utc"])
    assert len(trace["provider_p50"]) == len(row["pv_p50_used"])
    assert trace["final_p50"] == row["pv_p50_used"]


def test_limited_trial_is_scored_separately_and_leaves_plan_untouched():
    log, targets, bounds = [], {}, {}
    for day in pd.date_range("2026-11-01", periods=23, tz="UTC"):
        hours = pd.date_range(day + pd.Timedelta(hours=8), periods=7, freq="h")
        log.append({"issue_utc": day.isoformat(), "starts_utc": [t.isoformat() for t in hours],
                    "baseline_kw": [1]*7, "pv": {"p50": [1]*7}, "physical_kw": [2]*7,
                    "cloud_pct": [0]*7, "v3_kw": [1]*7, "v3_limited_kw": [1.5]*7})
        targets.update(dict.fromkeys(hours[:6], 1.))
        bounds[hours[-1]] = 3.
    current = log.pop()
    args = log, current, pd.Series(targets), [1]*7, [0]*7, [5]*7, {"latitude": 45, "longitude": 30}
    control = p.ensemble_v3.apply(*args)[0]
    plan, _, summary = p.ensemble_v3.apply(*args, bounds=pd.Series(bounds))
    assert plan == control
    assert summary["ahead"]["trial"]["hours"] == 132
    assert summary["ahead"]["trial"]["limited"] == 22
    assert summary["ahead"]["trial"]["shortfall_kwh"] == 33
    assert max(summary["ahead"]["trial_kw"].values()) > 1
