"""A full run logs every PV correction as a stage and applies only those switched on."""

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import time_machine

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import learning  # noqa: E402
import pipeline  # noqa: E402

from tests.test_addon_pipeline_run import fake_site  # noqa: E402, F401


def _ensemble_payload():
    """Members that disagree by day (radiation rising with the member number)."""
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    times = pd.date_range(now - timedelta(hours=2), periods=60, freq="h")
    sun = [max(0.0, 600 - abs(t.hour - 12) * 100) for t in times]
    hourly = {"time": [int(t.timestamp()) for t in times], "shortwave_radiation": sun}
    for number in range(1, 11):
        hourly[f"shortwave_radiation_member{number:02d}"] = [v * (0.5 + number / 10) for v in sun]
    return {"hourly": hourly}


def test_stages_and_ensemble_spread_are_logged_and_reported(fake_site, monkeypatch):  # noqa: F811
    monkeypatch.setattr(pipeline, "fetch_ensemble", lambda site: _ensemble_payload())
    report = pipeline.run()
    [entry] = learning.read_forecast_log(fake_site["data"] / "forecast_log.jsonl")
    assert {"ensemble", "snow"} <= set(entry["pv_stages"])
    spread = [v for v in entry["pv_ensemble_spread"] if v is not None]
    assert spread and min(spread) > 0
    learned = report["data"]["self_learning"]
    assert learned["pv_ensemble"]["status"] == "collecting"
    assert learned["pv_ensemble"]["available"] is True
    assert set(learned["pv_checks"]) == set(learning.CHECKED_STAGES)
    # Shadow only: a collecting ensemble leaves the band as it was.
    assert entry["pv_stages"]["ensemble"] == {"on": False}


# The simulated snowfall must occur at night. Daylight readings prove the panels clear.
@time_machine.travel(datetime(2026, 12, 21, 2, tzinfo=UTC), tick=False)
def test_a_switched_off_snow_closure_is_logged_but_not_applied(fake_site, monkeypatch):  # noqa: F811
    clear_sky = pipeline.archive_weather

    def snowy(site):
        weather, name, stale = clear_sky(site)
        # Frost: the snow stays on the panels (snow.py), depth alone does not prove opacity.
        weather = weather.assign(snow_depth=0.2, snowfall=0.0, temperature_2m=-15.0)
        weather.iloc[40, weather.columns.get_loc("snowfall")] = 10.0
        return weather, name, stale

    monkeypatch.setattr(pipeline, "archive_weather", snowy)
    # The check switched the closure off earlier; too little evidence now keeps it off.
    (fake_site["data"] / "pv_stage_checks.json").write_text(
        json.dumps({"snow": {"on": False}}), encoding="utf-8"
    )
    report = pipeline.run()
    assert max(report["hourly"]["pv_p50_kw"]) > 0.0
    assert report["data"]["snow"]["applied"] is False
    assert "Снег на панелях" not in report["notification"]
    [entry] = learning.read_forecast_log(fake_site["data"] / "forecast_log.jsonl")
    assert entry["pv_stages"]["snow"]["on"] is False
    snow = entry["pv_stages"]["snow"]
    assert max(snow["p10"]) == 0.0
    assert 0 < max(snow["p50"]) < max(entry["pv_p50_before_snow"])
