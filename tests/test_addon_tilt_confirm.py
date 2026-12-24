"""Scheduled tilt is an instruction. Only a confirmation changes manual geometry."""

import io
import json
from datetime import UTC, datetime
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from tests.test_addon_pipeline_run import fake_site  # noqa: F401
from tests.test_addon_pv_periods import (
    discovery,
    inputs,
    mppt,
    options_meta,
    pipeline,
    retrain,
    site,
)

import data_store  # isort: skip
import main  # isort: skip
import tilt  # isort: skip

RULE = "manual:06-01=15,11-01=50"
NOW = datetime(2026, 6, 5, 10, tzinfo=UTC)


def manual():
    opts = dict(site(), panel_name="East", panel_tilt_deg=50, panel_tilt_schedule=RULE)
    opts["extra_pv_arrays"][0].update(tilt_schedule=RULE, tilt_deg=50)
    return opts


def request(opts, *ids, day="2026-06-04", now=NOW):
    return {"date": day, "ids": list(ids), "revision": tilt.status(opts, now)["revision"]}


def test_mode_saved_for_main_extra_and_archived():
    opts = manual()
    assert options_meta.coerce_option("panel_tilt_schedule", "manual:11-01=50,06-01=15") == RULE
    extra = opts["extra_pv_arrays"]
    assert options_meta.coerce_option("extra_pv_arrays", extra) == extra
    past = [dict(extra[0], until="2026-06-01")]
    assert options_meta.coerce_option("pv_history", past) == past
    for invalid in ("manual:", "manual:06-01=15", "manual:02-29=30,12-01=60"):
        with pytest.raises(ValueError):
            options_meta.coerce_option("panel_tilt_schedule", invalid)
    assert tilt.status(site(), NOW)["rows"] == []


def test_station_midnight_upcoming_due_and_missed_season():
    opts = manual()

    def row(instant):
        return tilt.status(opts, datetime.fromisoformat(instant))["rows"][0]

    assert not row("2026-05-28T21:59Z")["soon"]
    assert row("2026-05-28T22:00Z")["soon"]
    assert not row("2026-05-31T21:59Z")["pending"]
    assert row("2026-05-31T22:00Z")["pending"]
    assert row("2026-10-30T00:00Z")["pending"]
    assert not row("2026-11-01T00:00Z")["pending"]
    assert row("2027-01-03T00:00Z")["due"] == "2027-06-01"


def test_confirm_late_one_then_remaining_and_reload(tmp_path):
    opts = manual()
    (tmp_path / "options.json").write_text(json.dumps(opts))
    opts = discovery.load_options(tmp_path)
    old = SimpleNamespace(geometry=pipeline.site_pv_geometry(opts))
    times = pd.DatetimeIndex(["2026-06-01", "2026-06-03 22:00", "2026-12-01"], tz="UTC")
    assert old.geometry.arrays[0].tilt_at(times).tolist() == [50, 50, 50]
    body = request(opts, "sensor.one")
    state = tilt.confirm(tmp_path, opts, NOW, body)
    assert [r["pending"] for r in state["rows"]] == [False, True]
    current = discovery.load_options(tmp_path)
    with pytest.raises(ValueError):
        tilt.confirm(tmp_path, current, NOW, body)
    assert not retrain.geometry_changed(old.geometry, current)
    assert mppt.scope(current, None) == mppt.scope(opts, None)
    pipeline.refresh_tilts(old, current)
    assert old.geometry.arrays[0].tilt_at(times).tolist() == [50, 15, 15]
    assert old.geometry.arrays[1].tilt_at(times).tolist() == [50, 50, 50]
    tilt.confirm(tmp_path, current, NOW, request(current, "sensor.two", day="2026-06-05"))
    state = tilt.status(discovery.load_options(tmp_path), NOW)
    assert not any(r["pending"] for r in state["rows"])
    assert [e["date"] for e in state["journal"]] == ["2026-06-05", "2026-06-04"]
    assert state["journal"][0]["due"] == "2026-06-01"


@pytest.mark.parametrize(
    "day, ids",
    [
        ("2026-05-31", ["sensor.one"]),
        ("2026-06-06", ["sensor.one"]),
        ("2026-06-03", ["sensor.one", "unknown"]),
        ("2026-06-03", ["sensor.one"] * 2),
        ("2026-06-03", []),
        ("2026-06-03", ["sensor.one", "sensor.two"]),
    ],
)
def test_invalid_batch_never_partially_saved(tmp_path, day, ids):
    opts = manual()
    opts["extra_pv_arrays"][0]["start"] = "2026-06-04"
    with pytest.raises(ValueError):
        tilt.confirm(tmp_path, opts, NOW, request(opts, *ids, day=day))
    assert not data_store.exists(tmp_path / tilt.FILE)


def test_training_excludes_unmeasured_change_hour_and_respects_prior_angle(tmp_path):
    opts = manual()
    now = datetime(2026, 11, 22, tzinfo=UTC)
    opts["panel_tilt_deg"] = opts["extra_pv_arrays"][0]["tilt_deg"] = 15
    state = tilt.confirm(
        tmp_path, opts, now, request(opts, "sensor.one", "sensor.two", day="2026-11-20", now=now)
    )
    assert len(state["journal"]) == 2
    opts["_tilt_log"] = state["journal"]
    audit, weather = inputs()
    geom = pipeline.site_pv_geometry(opts)
    exact, fit, lower = retrain._pv_frames(geom, weather, audit, opts)
    assert exact.pv_measured_kw.iloc[6:12].isna().all()
    assert fit.pv_measured_kw.iloc[6:12].isna().all() and not lower.iloc[6:12].any()
    for sl, angle in [(slice(0, 6), 15), (slice(12, 18), 50)]:
        fixed = site()
        fixed["panel_tilt_deg"] = fixed["extra_pv_arrays"][0]["tilt_deg"] = angle
        expected = pipeline.pv_weather_frame(
            pipeline.site_pv_geometry(fixed), weather, audit.index[sl], "_previous_day1"
        )
        np.testing.assert_allclose(exact.poa_forecast_kw.iloc[sl], expected.poa_forecast_kw)


def test_post_rereads_journal_and_rejects_stale_click(tmp_path, monkeypatch):
    opts = manual()
    (tmp_path / "options.json").write_text(json.dumps(opts))
    monkeypatch.setattr(main, "DATA", tmp_path)
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    monkeypatch.setattr(main, "datetime", SimpleNamespace(now=lambda tz: NOW))
    monkeypatch.setattr(main, "STATE", {"running": False})
    calls = []
    monkeypatch.setattr(pipeline, "run", lambda **kwargs: calls.append(kwargs))
    monkeypatch.setattr(
        main.threading, "Thread", lambda target, daemon: SimpleNamespace(start=target)
    )
    body = json.dumps(request(opts, "sensor.one", "sensor.two")).encode()
    handler = object.__new__(main.Handler)
    handler.path = "/api/tilt/confirm"
    handler.headers = {"Content-Length": str(len(body))}
    codes = []
    handler._json = lambda code, payload: codes.append(code)
    for _ in range(2):
        handler.rfile = io.BytesIO(body)
        handler.do_POST()
    assert codes == [200, 409]
    assert calls == [{"scheduled": False, "preview": True}]
    assert len(data_store.read_json(tmp_path / tilt.FILE)) == 2


def test_preview_never_calls_ha_services_or_replaces_the_scheduled_report(fake_site):  # noqa: F811
    fake_site["setup"](
        apply_mode=True,
        notifications=True,
        panel_tilt_schedule=RULE,
        panel_tilt_deg=50,
        panel_name="East",
    )
    root = fake_site["data"]
    data_store.write_json(
        root / tilt.FILE,
        [{"id": "East", "date": "2020-06-01", "angle": 15, "name": "East", "before": 50}],
    )
    report = pipeline.run(preview=True, scheduled=False)
    assert not fake_site["services"]
    assert not (root / "shadow_reports").exists()
    assert not data_store.exists(root / "forecast_log.jsonl")
    assert report["data"]["pv_arrays"][0]["tilt_deg"] == 15
