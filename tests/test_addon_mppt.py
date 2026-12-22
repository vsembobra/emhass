"""The optional MPPT sum must earn its place on matched, already observed hours."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

ADDON = Path(__file__).resolve().parents[1] / "addon_emhass_shadow"
sys.path[:0] = [str(ADDON / "app"), str(ADDON / "src")]
import mppt  # noqa: E402
import pipeline as p  # noqa: E402
import pv_lab  # noqa: E402

from tests.test_addon_pipeline_run import fake_site  # noqa: E402,F401
from tests.test_addon_shading import site  # noqa: E402


def test_scope_requires_complete_distinct_bindings():
    opts = site()
    key = mppt.scope(opts, None)
    assert key and key == mppt.scope(dict(opts, panel_name="Renamed"), None)
    assert key != mppt.scope(opts, "other")
    assert key != mppt.scope(dict(opts, panel_mppt="sensor.other"), None)
    assert not mppt.scope(dict(opts, panel_mppt=""), None)
    assert not mppt.scope(dict(opts, panel_mppt="sensor.two"), None)


def test_matched_hours_and_fallback():
    hours = pd.date_range("2026-06-01", periods=240, freq="h", tz="UTC")
    actual = pd.Series(2.0, index=hours)
    log = []
    for t in hours[::24]:
        log.append(
            {
                "issue_utc": t.isoformat(),
                "starts_utc": [x.isoformat() for x in pd.date_range(t, periods=24, freq="h")],
                "baseline_kw": [1.0] * 24,
                "shadow_mix": [1.5] * 24,
                "shadow_nowcast": [1.0] * 24,
                "shadow_mppt": [2.0] * 5 + [0.0] * 19,
                "mppt_key": "pair",
            }
        )

    def picks(key):
        return pv_lab.select(log, actual, hours[-1], "UTC", key)

    assert picks("new")["near"]["model"] == "mix"
    selected = picks("pair")
    assert selected["near"]["model"] == "mppt"
    assert selected["ahead"]["model"] == "mix"
    assert (
        pv_lab.choose(log[-1], selected, [0.0] * 24, [1.8] * 24) == [1.0] + [1.8] * 4 + [1.5] * 19
    )
    for row in log[:5]:
        row.pop("shadow_mppt")
    assert picks("pair")["near"] == {"model": "mix", "hours": 40, "mppt_hours": 20}
    assert pv_lab.select(log, actual, hours[-1], "UTC")["near"]["model"] == "mix"


def test_forecast_log_mppt_and_missing_bundle(fake_site, monkeypatch):  # noqa: F811
    opts = fake_site["setup"](**site())
    geometry = p.site_pv_geometry(opts)

    def predict(frame):
        return pd.DataFrame(
            {"pv_p10_kw": 0.1, "pv_p50_kw": 1.0, "pv_p90_kw": 2.0}, index=frame.index
        )

    monkeypatch.setattr(
        p.PvQuantileBundle, "load", lambda path: SimpleNamespace(geometry=geometry, predict=predict)
    )
    assert p.run()["data"]["pv_sources"]["mppt"] is None
    monkeypatch.setattr(mppt, "predict", lambda *args: [1.2] * len(args[-1]))
    report = p.run()
    saved = p.learning.read_forecast_log(fake_site["data"] / "forecast_log.jsonl")[-1]
    assert saved["mppt_key"]
    assert len(saved["shadow_mppt"]) == len(saved["starts_utc"])
    assert report["data"]["pv_sources"]["mppt"] == pytest.approx(
        sum(saved["shadow_mppt"][:24]), abs=0.01
    )
    assert saved["pv_p50_used"] == pytest.approx(saved["baseline_kw"], abs=0.001)


def test_worker_trains_each_sensor_and_rejects_incomplete_set(monkeypatch, tmp_path):
    import retrain

    times = pd.date_range("2026-07-01", periods=60, freq="h", tz="UTC")
    audit = pd.DataFrame({"pv_measured_kw": 3.0, "pv_filter": "keep"}, index=times)
    stats = {
        key: [{"start": t.isoformat(), "mean": value + i * sign} for i, t in enumerate(times)]
        for key, value, sign in [("sensor.one", 1000, 1), ("sensor.two", 2000, -1)]
    }
    fitted = []

    def fit(path, part, params, weather):
        fitted.append((params["panel_kwp"], part.pv_measured_kw.iloc[0]))
        assert params["extra_pv_arrays"] == []

    monkeypatch.setattr(retrain, "_fit_pv", fit)
    monkeypatch.setattr(p, "ha_get", lambda *a, **kw: {"attributes": {"unit_of_measurement": "W"}})
    monkeypatch.setattr(p, "fetch_statistics", lambda *a: stats)

    def run():
        mppt.schedule(tmp_path, "key", site(), audit, pd.DataFrame())
        assert mppt._WORKER.acquire(timeout=5)
        mppt._WORKER.release()
        return p.data_store.read_json(tmp_path / "mppt.json")["status"]

    assert run() == "ready"
    assert fitted == [(4, 1.0), (3, 2.0)]
    stats["sensor.two"] = []
    assert run() == "failed"
    assert len(fitted) == 2


def test_training_masks_only_inactive_array_and_invalidates_old_scope(monkeypatch, tmp_path):
    import retrain

    from tests.test_addon_shading import history

    audit, stats = history("2026-06-01", 30, lambda h: (h.day >= 5) & ((h.day < 12) | (h.day > 21)) & (h.hour != 11))
    monkeypatch.setattr(p, "ha_get", lambda *a, **kw: {"attributes": {"unit_of_measurement": "W"}})
    monkeypatch.setattr(p, "fetch_statistics", lambda *a: stats)
    fitted = []
    monkeypatch.setattr(retrain, "_fit_pv", lambda path, part, *args: fitted.append(part.pv_measured_kw))
    mppt.train(tmp_path, site(), audit, None)
    one, two = fitted
    assert one.loc["2026-06-02 11:00"] > 0
    assert pd.isna(two.loc["2026-06-02 11:00"])
    assert pd.isna(two.loc["2026-06-15 11:00"])
    assert two.loc["2026-06-25 11:00"] == 0
    assert two.loc["2026-06-25 12:00"] > 0
    assert mppt.scope(site(), None) != mppt.scope(dict(site(), time_zone="UTC"), None)
