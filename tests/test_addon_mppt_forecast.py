"""Offline per-string comparison uses aligned targets and historical measurements only."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon_emhass_shadow" / "tools"))
import mppt_forecast as lab  # noqa: E402


def test_pair_watts_and_mismatches():
    idx = pd.date_range("2026-06-01", periods=4, freq="h", tz="UTC")
    data = {
        k: [{"start": t.isoformat(), "mean": v} for t, v in zip(idx, values)]
        for k, values in [("a", [200, 0, 200, -5]), ("b", [800, 100, 900, 1005])]
    }
    site = pd.Series([1, 0.1, 3, 1], index=idx)
    pair = lab.measurements(data, ["a", "b"], site)
    assert pair.iloc[0].tolist() == [0.2, 0.8]
    assert pair.iloc[1].tolist() == [0, 0.1]
    assert pair.iloc[2:].isna().all().all()
    with pytest.raises(ValueError):
        lab.measurements(data, ["a", "a"], site)


@pytest.mark.parametrize(
    "key,kwp,target", [("pv1", 3.5, 0.6), ("pv2", 3.5, 1.0), ("control", 7.0, 1.6)]
)
def test_forecast_target_and_cutoff(monkeypatch, key, kwp, target):
    idx = pd.date_range("2026-06-01", periods=28, freq="h", tz="UTC")
    pair = pd.DataFrame({"pv1": 0.6, "pv2": 1.0}, index=idx)
    pair.iloc[:2] = 0.3
    audit = pd.DataFrame({"pv_measured_kw": 1.6, "soc_mean": 0.4}, index=idx)

    def fit(path, train, site, weather):
        assert site["panel_kwp"] == kwp and not site["extra_pv_arrays"]
        assert train.index.max() == idx[2] and weather.index.max() == idx[3]
        assert train.pv_measured_kw.iloc[:2].isna().all()
        assert train.pv_measured_kw.iloc[2] == target
        assert train.soc_mean.eq(0.4).all()

    monkeypatch.setattr(lab.retrain, "_fit_pv", fit)
    model = SimpleNamespace(
        geometry=None, predict=lambda frame: pd.DataFrame({"pv_p50_kw": [target]})
    )
    monkeypatch.setattr(lab.pipeline.PvQuantileBundle, "load", lambda path: model)
    monkeypatch.setattr(lab.pipeline, "pv_weather_frame", lambda *args: None)
    forecast = lab.forecast(
        key, {"panel_kwp": 3.5}, audit, pair, audit, pd.Series([idx[3]], index=idx[-1:])
    )
    assert forecast.loc[idx[-1]] == target
