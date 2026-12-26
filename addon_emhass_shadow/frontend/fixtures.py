"""Build offline browser fixtures from the add-on's fake site, never from Home Assistant."""

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from tests import test_addon_day_charts as forecast
from tests import test_addon_energy_history as energy
from tests import test_addon_pipeline_run as station
from tests.fixture_clock import fixture_clock


def main(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)

    def save(name, payload):
        (directory / f"{name}.json").write_text(
            json.dumps(payload, default=str, allow_nan=False), encoding="utf-8"
        )

    with TemporaryDirectory() as temp, pytest.MonkeyPatch.context() as patch:
        station.fake_site.__wrapped__(patch, Path(temp))
        with fixture_clock():
            report = station.pipeline.run()
        save("report", report)
        opts = station.default_options()
        opts["deferrable_loads"] = [
            {"name": "Котёл", "power_kw": 6, "hours": 1, "mode": "observe", "entity": "climate.boiler"}
        ]
        save("options", {"groups": station.pipeline.options_meta.options_view(opts, {}, {})})
    with TemporaryDirectory() as temp, pytest.MonkeyPatch.context() as patch:
        report = forecast.site.__wrapped__(Path(temp), patch)
        save("day", forecast.charts.day_charts(report, forecast.NOW, live=False))
    with TemporaryDirectory() as temp, pytest.MonkeyPatch.context() as patch:
        opts = energy.site.__wrapped__(patch, Path(temp))
        history = {
            opts["entity_grid_power"]: energy.states((0, 4000), (30, -3000), (60, 0)),
            opts["entity_load_power"]: energy.states((0, 1000), (60, 3000)),
            opts["entity_battery_power"]: energy.states((0, -2000), (15, 1000)),
        }
        patch.setattr(station.pipeline, "fetch_history", lambda *_: history)
        periods = {}
        for period in ("day", "week", "month"):
            status, data = energy.request(f"period={period}&date=2026-06-17")
            assert status == 200
            periods[period] = data
        save("energy", periods)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
