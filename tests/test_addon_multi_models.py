"""A model trained on another inverter set is never used for the plan.

After an inverter is added, a load model that learned the master's load
alone would size the plan and the reserve on about half the load.
"""

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import pipeline  # noqa: E402
import retrain  # noqa: E402

from tests.test_addon_multi_state import _setup  # noqa: E402
from tests.test_addon_pipeline_run import fake_site  # noqa: E402, F401
from tests.test_addon_pv_geometry_retrain import SITE, _Champion, _frame  # noqa: E402
from tests.test_addon_retrain import _audit  # noqa: E402

LOAD = "load_quantiles_v1"
NEW_SET = "abcdef123456"


@pytest.fixture
def models(monkeypatch, tmp_path):
    monkeypatch.setattr(retrain, "MODELS", tmp_path)
    return tmp_path


def _sidecar(path: Path):
    return json.loads((path / pipeline.MODEL_SET_FILE).read_text(encoding="utf-8"))


def test_promotion_writes_the_inverter_set(models):
    assert retrain._retrain_load(_audit(30))["status"] == "promoted"
    assert _sidecar(models / LOAD) == {"inverter_set": None}
    assert pipeline.bundle_inverter_set(models / LOAD) is None
    retrain._retrain_load(_audit(40, end="2026-11-30 00:00"), {"inverter_set": NEW_SET})
    assert pipeline.bundle_inverter_set(models / LOAD) == NEW_SET


def test_missing_sidecar_is_the_master_only_set(models):
    retrain._retrain_load(_audit(30))
    (models / LOAD / pipeline.MODEL_SET_FILE).unlink()
    assert pipeline.bundle_inverter_set(models / LOAD) is None
    # Single install, no sidecar: the champion stays fair, as before.
    info = retrain._retrain_load(_audit(31, end="2026-11-21 00:00"))
    assert info["status"] == "kept"


def test_champion_of_another_set_is_replaced_by_a_fit_on_fresh_rows(models):
    retrain._retrain_load(_audit(30))  # master only
    before = (models / LOAD / "bundle.json").read_text()
    # One more day: too little fresh data to compare, enough to fit.
    info = retrain._retrain_load(_audit(31, end="2026-11-21 00:00"), {"inverter_set": NEW_SET})
    assert info["status"] == "promoted"
    assert info["inverter_set_changed"] is True
    assert (models / LOAD / "bundle.json").read_text() != before
    assert pipeline.bundle_inverter_set(models / LOAD) == NEW_SET


def test_champion_of_another_set_goes_aside_when_no_fit_is_possible(models):
    retrain._retrain_load(_audit(30))  # master only
    audit = _audit(31, end="2026-11-21 00:00")
    audit["load_filter"] = "inverter_set"  # every row is a partial sum
    audit.iloc[-10:, audit.columns.get_loc("load_filter")] = "keep"
    with pytest.raises(ValueError):
        retrain._retrain_load(audit, {"inverter_set": NEW_SET})
    assert not (models / LOAD).exists()
    assert (models / f"{LOAD}.other_set" / "bundle.json").exists()


def test_failed_fit_keeps_a_champion_of_the_same_set(models, monkeypatch):
    retrain._retrain_load(_audit(30), {"inverter_set": NEW_SET})

    def broken(*args, **kwargs):
        raise RuntimeError("fit failed")

    monkeypatch.setattr(retrain.LoadQuantileBundle, "fit", broken)
    with pytest.raises(RuntimeError):
        retrain._retrain_load(_audit(40, end="2026-11-30 00:00"), {"inverter_set": NEW_SET})
    assert (models / LOAD / "bundle.json").exists()


def test_pv_champion_of_another_set_is_rebuilt_on_the_settings(models, monkeypatch):
    audit, weather = _frame()
    live = models / pipeline.PV_MODEL
    live.mkdir()
    (live / "bundle.json").write_text("{}")  # master only: no sidecar
    monkeypatch.setattr(retrain, "_try_load", lambda loader, path: _Champion())
    captured = {}

    def fake_fit(frame, geometry, **kwargs):
        captured["geometry"] = geometry
        raise ValueError("too few rows")

    monkeypatch.setattr(retrain.PvQuantileBundle, "fit", fake_fit)
    # Same geometry as the champion: only the inverter set differs.
    site = {**SITE, "panel_azimuth_deg": 210.0, "inverter_set": NEW_SET}
    with pytest.raises(ValueError):
        retrain._retrain_pv(audit, site, weather)
    assert captured["geometry"].estimated_from_data is True  # the settings' geometry
    assert not live.exists()
    assert (models / f"{pipeline.PV_MODEL}.other_set" / "bundle.json").exists()


def test_pv_champion_of_the_same_set_is_kept(models, monkeypatch):
    audit, weather = _frame()
    monkeypatch.setattr(retrain, "_try_load", lambda loader, path: _Champion())
    result = retrain._retrain_pv(audit, {**SITE, "panel_azimuth_deg": 210.0}, weather)
    assert result["status"] == "kept" and "inverter_set_changed" not in result


def test_retrain_site_carries_the_current_inverter_set(fake_site, monkeypatch):  # noqa: F811
    _setup(fake_site, "parallel")
    seen = {}
    monkeypatch.setattr(retrain, "DATA", fake_site["data"])
    monkeypatch.setattr(retrain, "STATE", fake_site["data"] / "retrain_state.json")
    monkeypatch.setattr(retrain, "MODELS", fake_site["data"] / "models")
    expected = pipeline.inverter_set_fingerprint(pipeline.resolve_entities(pipeline.options()))
    monkeypatch.setattr(retrain, "_audit_frame", lambda: _audit(3).assign(inverter_set=expected))
    monkeypatch.setattr(retrain, "_ensure_weather_history", lambda site, start: None)
    monkeypatch.setattr(retrain, "_retrain_load", lambda a, site, w: seen.setdefault("load", site) and {})
    monkeypatch.setattr(retrain, "_retrain_pv", lambda a, site, w: seen.setdefault("pv", site) and {})
    retrain.retrain_if_due(force=True)
    assert expected and seen["load"]["inverter_set"] == expected


def test_a_hole_in_the_weather_history_retries_the_retrain_the_next_day(fake_site, monkeypatch):  # noqa: F811
    """Models fitted on weather with a hole are "kept", not "failed": without
    the flag the next attempt waited the whole interval."""
    weather = pd.DataFrame({"temperature_2m": [1.0]}, index=pd.DatetimeIndex(["2026-11-01"], tz="UTC"))
    weather.attrs["incomplete"] = True
    runs = []
    models = fake_site["data"] / "models"
    for name in (LOAD, pipeline.PV_MODEL):
        (models / name).mkdir(parents=True, exist_ok=True)
        (models / name / "bundle.json").write_text("{}")
    monkeypatch.setattr(retrain, "DATA", fake_site["data"])
    monkeypatch.setattr(retrain, "STATE", fake_site["data"] / "retrain_state.json")
    monkeypatch.setattr(retrain, "MODELS", models)
    monkeypatch.setattr(retrain, "_audit_frame", lambda: _audit(3))
    monkeypatch.setattr(retrain, "_ensure_weather_history", lambda site, start: weather)
    monkeypatch.setattr(retrain, "_fill_audit_temperature", lambda audit, w: audit)
    monkeypatch.setattr(retrain, "pv_geometry_changed", lambda models_dir, site: False)
    monkeypatch.setattr(retrain, "_retrain_load", lambda a, site, w: runs.append(1) or {"status": "kept"})
    monkeypatch.setattr(retrain, "_retrain_pv", lambda a, site, w: {"status": "kept"})

    def two_days_later():
        state = retrain._load_state()
        state["last_retrain_utc"] = (pd.Timestamp.now("UTC") - pd.Timedelta(days=2)).isoformat()
        retrain._save_state(state)
        retrain.retrain_if_due()
        return len(runs)

    retrain.retrain_if_due(force=True)
    assert two_days_later() == 2  # the hole: retried well before the interval
    weather.attrs["incomplete"] = False
    assert two_days_later() == 3  # still flagged by the last attempt; this one is whole
    assert two_days_later() == 3  # nothing failed: back on the schedule


def test_the_daily_retry_fits_only_the_model_that_failed(fake_site, monkeypatch):  # noqa: F811
    """A PV model that can never be fitted re-duelled the load model every day."""
    weather = pd.DataFrame({"temperature_2m": [1.0]}, index=pd.DatetimeIndex(["2026-11-01"], tz="UTC"))
    runs = []
    models = fake_site["data"] / "models"
    (models / LOAD).mkdir(parents=True, exist_ok=True)
    (models / LOAD / "bundle.json").write_text("{}")
    monkeypatch.setattr(retrain, "DATA", fake_site["data"])
    monkeypatch.setattr(retrain, "STATE", fake_site["data"] / "retrain_state.json")
    monkeypatch.setattr(retrain, "MODELS", models)
    monkeypatch.setattr(retrain, "_audit_frame", lambda: _audit(3))
    monkeypatch.setattr(retrain, "_ensure_weather_history", lambda site, start: weather)
    monkeypatch.setattr(retrain, "_fill_audit_temperature", lambda audit, w: audit)
    monkeypatch.setattr(retrain, "pv_geometry_changed", lambda models_dir, site: False)
    monkeypatch.setattr(retrain, "_retrain_load", lambda a, site, w: runs.append("load") or {"status": "kept"})

    def no_pv(a, site, w):
        runs.append("pv")
        raise ValueError("no PV sensor")

    monkeypatch.setattr(retrain, "_retrain_pv", no_pv)
    retrain.retrain_if_due(force=True)
    state = retrain._load_state()
    state["last_retrain_utc"] = (pd.Timestamp.now("UTC") - pd.Timedelta(days=2)).isoformat()
    state["pv_model_tried"] = pipeline.PV_MODEL
    retrain._save_state(state)
    retrain.retrain_if_due()
    assert runs == ["load", "pv", "pv"]
    models_state = retrain._load_state()["models"]
    assert models_state["load"] == {"status": "kept"} and models_state["pv"]["status"] == "failed"


# -- the live run -------------------------------------------------------------


def _live_bundles(site, monkeypatch, inverter_set):
    """Stub load/PV bundles in the run's model directory with a sidecar."""
    opts = pipeline.options()
    for name in (LOAD, pipeline.PV_MODEL):
        path = site["data"] / "models" / name
        path.mkdir(parents=True, exist_ok=True)
        (path / "bundle.json").write_text("{}")
        if inverter_set != "missing":
            (path / pipeline.MODEL_SET_FILE).write_text(json.dumps({"inverter_set": inverter_set}))

    def load_prediction(bundle, audit, starts, issue, weather):
        return pd.DataFrame(
            {f"load_{q}_kw": v for q, v in (("p10", 0.5), ("p50", 1.0), ("p90", 1.5))}, index=starts
        )

    class PvBundle:
        geometry = pipeline.site_pv_geometry(opts)

        def predict(self, frame):
            return pd.DataFrame(
                {f"pv_{q}_kw": v for q, v in (("p10", 0.0), ("p50", 0.1), ("p90", 0.2))},
                index=frame.index,
            )

    monkeypatch.setattr(pipeline.LoadQuantileBundle, "load", lambda path: object())
    monkeypatch.setattr(pipeline, "forecast_load", load_prediction)
    monkeypatch.setattr(pipeline.PvQuantileBundle, "load", lambda path: PvBundle())


def test_run_falls_back_on_models_of_another_set(fake_site, monkeypatch):  # noqa: F811
    _setup(fake_site, "parallel")
    _live_bundles(fake_site, monkeypatch, "missing")  # trained on the master alone
    data = pipeline.run()["data"]
    assert data["load_method"] == "fallback"
    assert data["load_fallback_reason"] == f"ValueError: {pipeline.OTHER_SET_REASON}"
    assert data["pv_fallback_reason"] == pipeline.OTHER_SET_REASON
    assert data["models_learning"] is True
    log = json.loads(pipeline.data_store.read_text(fake_site["data"] / "forecast_log.jsonl").splitlines()[-1])
    assert log["load"]["method"] == "fallback" and log["pv"]["method"] == "fallback"


def test_run_uses_models_of_the_current_set(fake_site, monkeypatch):  # noqa: F811
    _setup(fake_site, "parallel")
    current = pipeline.inverter_set_fingerprint(pipeline.resolve_entities(pipeline.options()))
    _live_bundles(fake_site, monkeypatch, current)
    data = pipeline.run()["data"]
    assert data["load_method"] == "model" and data["load_fallback_reason"] is None
    assert "pv_fallback_reason" not in data


def test_single_run_without_sidecar_uses_its_models(fake_site, monkeypatch):  # noqa: F811
    _live_bundles(fake_site, monkeypatch, "missing")
    data = pipeline.run()["data"]
    assert data["load_method"] == "model" and data["load_fallback_reason"] is None
    assert "pv_fallback_reason" not in data
    assert data["models_learning"] is False


def _scheduled_env(monkeypatch, tmp_path, last_age):
    """retrain_if_due on the schedule: interval 7 d, last retrain last_age ago."""
    from datetime import UTC, datetime

    monkeypatch.setattr(retrain, "DATA", tmp_path)
    monkeypatch.setattr(retrain, "STATE", tmp_path / "retrain_state.json")
    monkeypatch.setattr(retrain, "MODELS", tmp_path / "models")
    (tmp_path / "options.json").write_text(
        json.dumps({"retrain_interval_days": 7, "latitude": 1, "longitude": 2}), encoding="utf-8"
    )
    state = {
        "last_retrain_utc": (datetime.now(UTC) - last_age).isoformat(),
        "models": {},
        "pv_model_tried": pipeline.PV_MODEL,
    }
    (tmp_path / "retrain_state.json").write_text(json.dumps(state))
    live = tmp_path / "models" / pipeline.PV_MODEL
    live.mkdir(parents=True)
    (live / "bundle.json").write_text(json.dumps({"target_method": retrain.TARGET_METHOD}))
    ran = []
    monkeypatch.setattr(retrain, "_audit_frame", lambda: ran.append(True) or _audit(3))
    monkeypatch.setattr(retrain, "_ensure_weather_history", lambda site, start: None)
    monkeypatch.setattr(retrain, "_retrain_load", lambda a, site, w: {"status": "failed"})
    monkeypatch.setattr(retrain, "_retrain_pv", lambda a, site, w: {"status": "kept"})
    monkeypatch.setattr(retrain, "pv_geometry_changed", lambda models_dir, site: False)
    return ran


def test_set_aside_bundle_retrains_without_waiting_for_the_schedule(monkeypatch, tmp_path):
    from datetime import timedelta

    ran = _scheduled_env(monkeypatch, tmp_path, timedelta(days=2))
    retrain.retrain_if_due()
    assert not ran  # nothing set aside: the schedule holds
    aside = tmp_path / "models" / f"{LOAD}.other_set"
    aside.mkdir()
    (aside / "bundle.json").write_text("{}")
    retrain.retrain_if_due()
    assert ran  # the load model of another set went aside: retrain now
    # At most once a day: the retrain that set it aside was just now.
    from datetime import UTC, datetime

    state = retrain._load_state()
    state["last_retrain_utc"] = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    retrain._save_state(state)
    ran.clear()
    retrain.retrain_if_due()
    assert not ran


def test_failed_model_retrains_daily_not_after_the_whole_interval(monkeypatch, tmp_path):
    from datetime import timedelta

    ran = _scheduled_env(monkeypatch, tmp_path, timedelta(days=2))
    retrain.retrain_if_due()
    assert not ran  # no failure on record: the schedule holds
    state = retrain._load_state()
    state["models"] = {"load": {"status": "kept"}, "pv": {"status": "failed", "error": "weather"}}
    retrain._save_state(state)
    retrain.retrain_if_due()
    assert ran  # the PV model failed two days ago: try again now
    from datetime import UTC, datetime

    state = retrain._load_state()
    state["last_retrain_utc"] = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    retrain._save_state(state)
    ran.clear()
    retrain.retrain_if_due()
    assert not ran  # at most once a day


def test_new_array_stops_old_pv_model_before_successful_retrain(fake_site, monkeypatch):  # noqa: F811
    _live_bundles(fake_site, monkeypatch, "missing")
    fake_site["setup"](extra_pv_arrays=[{"name": "East", "kwp": 3, "tilt_deg": 25, "azimuth_deg": 90}])
    data = pipeline.run()["data"]
    assert data["load_method"] == "model"
    assert data["models_learning"] and "панел" in data["pv_fallback_reason"]
    log = json.loads(pipeline.data_store.read_text(fake_site["data"] / "forecast_log.jsonl").splitlines()[-1])
    assert log["pv"]["method"] == "fallback"


def test_foreign_bundle_and_audit_cannot_train_as_new_set(monkeypatch, tmp_path):
    from datetime import timedelta

    _scheduled_env(monkeypatch, tmp_path, timedelta(hours=1))
    retrain._write_inverter_set(tmp_path / "models" / pipeline.PV_MODEL, {"inverter_set": "old"})
    monkeypatch.setattr(retrain, "_enabled", lambda: False)
    audit = _audit(3)
    audit["inverter_set"] = "old"
    audit.loc[audit.index[-1], "inverter_set"] = "new"
    monkeypatch.setattr(retrain, "_audit_frame", lambda: audit)
    seen = []
    monkeypatch.setattr(retrain, "_retrain_pv",
                        lambda a, site, w: seen.extend(a.inverter_set.dropna()) or {"status": "failed"})
    site = {"latitude": 1, "longitude": 2, "inverter_set": "new"}
    retrain.retrain_if_due(site=site)
    retrain.retrain_if_due(site=site)
    assert seen == ["new"]


def test_stale_period_sidecar_is_detected_even_after_state_was_saved(monkeypatch, tmp_path):
    from datetime import timedelta

    ran = _scheduled_env(monkeypatch, tmp_path, timedelta(hours=1))
    monkeypatch.setattr(retrain, "_enabled", lambda: False)
    directory = tmp_path / "models" / pipeline.PV_MODEL
    (directory / "pv_periods.json").write_text('"old"')
    retrain.retrain_if_due()
    assert ran
    ran.clear()
    retrain.retrain_if_due()
    assert not ran
