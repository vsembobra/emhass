"""Weather history and the PV model follow the site's coordinates.

The history of as-of forecasts was extended forever from wherever it was
first fetched, and the PV model was compared with the settings by panel
geometry alone: a corrected (or newly read) location kept training the
model on another place's weather.
"""

import json
import sys
from pathlib import Path

import pandas as pd

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import data_store  # noqa: E402
import pipeline  # noqa: E402
import retrain  # noqa: E402

from emhass.pv_quantiles import PvGeometry  # noqa: E402

SITE = {"latitude": 45.0, "longitude": 34.0, "panel_tilt_deg": 35.0, "panel_azimuth_deg": 180.0, "panel_kwp": 7.0}
FAR = {**SITE, "latitude": 41.0, "longitude": 29.0}  # hundreds of km away
NEAR = {**SITE, "latitude": 45.005, "longitude": 34.005}  # well inside one weather grid cell


def _chunk(start, end, value):
    hours = pd.date_range(start, end, freq="h", tz="UTC", name="start_utc")  # as fetched
    return pd.DataFrame({"shortwave_radiation_previous_day1": value}, index=hours)


def _store(tmp_path, location):
    fetch_end = pd.Timestamp.now(tz="UTC").floor("h") - pd.Timedelta(days=1)
    full = _chunk(fetch_end - pd.Timedelta(days=3), fetch_end, 100.0)
    full.reset_index(names="start_utc").to_json(
        tmp_path / "weather.jsonl", orient="records", lines=True, date_format="iso"
    )
    if location is not None:
        (tmp_path / "weather.location.json").write_text(json.dumps(location))
    return full


def _fetching(monkeypatch):
    fetched = []

    def fake(site, start, end):
        fetched.append((site["latitude"], site["longitude"]))
        return _chunk(start, end, 300.0)

    monkeypatch.setattr(retrain, "_fetch_weather_chunk", fake)
    return fetched


def test_a_moved_site_refetches_its_whole_weather_history(tmp_path, monkeypatch):
    monkeypatch.setattr(retrain, "WEATHER_HIST", tmp_path / "weather.jsonl")
    full = _store(tmp_path, {"latitude": 45.0, "longitude": 34.0})
    fetched = _fetching(monkeypatch)
    weather = retrain._ensure_weather_history(FAR, full.index[0])
    assert fetched and set(fetched) == {(41.0, 29.0)}
    assert (weather["shortwave_radiation_previous_day1"] == 300.0).all()  # nothing of the old place
    assert data_store.read_json(tmp_path / "weather.location.json") == {"latitude": 41.0, "longitude": 29.0}


def test_a_history_without_a_recorded_location_is_refetched_once(tmp_path, monkeypatch):
    monkeypatch.setattr(retrain, "WEATHER_HIST", tmp_path / "weather.jsonl")
    full = _store(tmp_path, None)  # written before the location was recorded
    fetched = _fetching(monkeypatch)
    retrain._ensure_weather_history(SITE, full.index[0])
    assert fetched
    fetched.clear()
    retrain._ensure_weather_history(SITE, full.index[0])
    assert not fetched


def test_rounding_of_the_coordinates_keeps_the_history(tmp_path, monkeypatch):
    monkeypatch.setattr(retrain, "WEATHER_HIST", tmp_path / "weather.jsonl")
    full = _store(tmp_path, {"latitude": 45.0, "longitude": 34.0})
    fetched = _fetching(monkeypatch)
    weather = retrain._ensure_weather_history(NEAR, full.index[0])
    assert not fetched and len(weather) == len(full)


def test_a_moved_site_rebuilds_the_pv_model(tmp_path):
    built = PvGeometry(45.0, 34.0, 35.0, 180.0, 7.0)
    assert not retrain.geometry_changed(built, SITE)
    assert not retrain.geometry_changed(built, NEAR)
    assert retrain.geometry_changed(built, FAR)
    folder = tmp_path / pipeline.PV_MODEL
    folder.mkdir()
    (folder / "bundle.json").write_text(json.dumps({"geometry": built.__dict__}))
    assert retrain.pv_geometry_changed(tmp_path, FAR)
    # The once-per-setting retry key sees the move, so the rebuild runs right away.
    assert retrain._panel_key(FAR) != retrain._panel_key(SITE)
