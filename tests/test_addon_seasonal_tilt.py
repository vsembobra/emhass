"""Annual PV settings must follow station-local days and survive model storage."""

from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from emhass.pv_quantiles import PvQuantileBundle, clear_sky_power_kw, plane_power_kw
from tests.test_addon_pv_periods import mppt, options_meta, pipeline, retrain, site
from tests.test_pv_quantiles import FAST_PARAMS, needs_lightgbm

RULE = "03-01=28.5,11-01=65"


def seasonal():
    opts = dict(site(), panel_tilt_schedule=RULE)
    opts["extra_pv_arrays"][0]["tilt_schedule"] = "04-10=20,09-15=55"
    return opts


@pytest.mark.parametrize(
    "value",
    [
        "03-01=30",
        "04-31=20,05-01=60",
        "02-29=30,01-01=40",
        "01-01=20,01-01=40",
        "03-01=91,11-01=25",
        "06-01=-1,09-01=30",
        "05-01=nan,11-01=30",
        True,
    ],
)
def test_invalid_schedule(value):
    with pytest.raises(ValueError):
        options_meta.coerce_option("panel_tilt_schedule", value)
    with pytest.raises(ValueError):
        options_meta.coerce_option(
            "extra_pv_arrays", [dict(site()["extra_pv_arrays"][0], tilt_schedule=value)]
        )


def test_settings_scope_and_archived_schedule():
    assert options_meta.coerce_option("panel_tilt_schedule", "11-01=65,03-01=28.5") == RULE
    assert options_meta.coerce_option("panel_tilt_schedule", "") == ""
    opts = seasonal()
    past = dict(opts["extra_pv_arrays"][0], until="2026-06-01")
    assert options_meta.coerce_option("pv_history", [past]) == [past]
    for change in [
        dict(site(), panel_tilt_schedule=RULE),
        dict(site(), extra_pv_arrays=opts["extra_pv_arrays"]),
    ]:
        assert mppt.scope(change, None) != mppt.scope(site(), None)
        assert pipeline.pv_scope(change, change, None, "model") != pipeline.pv_scope(
            site(), site(), None, "model"
        )
        assert retrain.geometry_changed(pipeline.site_pv_geometry(site()), change)


def test_local_midnight_year_wrap_and_independent_rows():
    a, b = pipeline.site_pv_geometry(seasonal()).arrays
    times = pd.to_datetime(
        [
            "2027-02-28 22:59",
            "2027-02-28 23:00",
            "2027-04-09 22:00",
            "2027-10-31 23:00",
            "2028-01-01 00:00",
            "2028-02-29 12:00",
        ],
        utc=True,
    )
    np.testing.assert_equal(a.tilt_at(times).to_numpy(), [65, 28.5, 28.5, 65, 65, 65])
    np.testing.assert_equal(b.tilt_at(times).to_numpy(), [55, 55, 20, 55, 55, 55])


def test_forecast_crossing_change_matches_daily_fixed_geometry():
    a = pipeline.site_pv_geometry(seasonal()).arrays[0]
    hours = pd.date_range("2026-02-27 23:00", periods=48, freq="h", tz="UTC")
    light = pd.Series(450.0, index=hours)
    for fn, args in [(clear_sky_power_kw, ()), (plane_power_kw, (light, light, light / 3))]:
        result = fn(a, hours, *args)
        for subset, tilt in [(hours[:24], 65), (hours[24:], 28.5)]:
            expected = fn(replace(a, tilt_deg=tilt, tilt_schedule=""), hours, *args)
            np.testing.assert_allclose(result.loc[subset], expected.loc[subset])


@needs_lightgbm
def test_seasonal_bundle_roundtrip(tmp_path):
    geometry = pipeline.site_pv_geometry(seasonal())
    idx = pd.date_range("2026-02-20", periods=16 * 24, freq="h", tz="UTC")
    sun = clear_sky_power_kw(geometry, idx)
    frame = pd.DataFrame(
        {
            "pv_measured_kw": sun * 0.8,
            "poa_forecast_kw": sun * 0.9,
            "cloud_cover_pct": 15,
            "temp_air_c": 12,
        },
        index=idx,
    )
    model = PvQuantileBundle.fit(frame, geometry, params=FAST_PARAMS)
    model.save(tmp_path)
    restored = PvQuantileBundle.load(tmp_path)
    assert restored.geometry.arrays[0].tilt_schedule == RULE
    pd.testing.assert_frame_equal(restored.predict(frame), model.predict(frame))


def test_report_uses_issued_local_angle_without_changing_scope():
    opts = seasonal()
    for when, angles in [("2027-02-28T22:00Z", [65, 55]), ("2027-02-28T23:00Z", [28.5, 55])]:
        assert [
            row["tilt_deg"] for row in pipeline.pv_arrays_report(opts, pd.Timestamp(when))
        ] == angles


def test_old_schedule_does_not_leak_into_current_period():
    from tests.test_addon_pv_periods import inputs

    audit, weather = inputs()
    opts = dict(seasonal(), panel_start="2026-11-20", extra_pv_arrays=[])
    opts["pv_history"] = [
        {
            "name": "Old",
            "kwp": 4,
            "tilt_deg": 15,
            "azimuth_deg": 180,
            "mppt": "sensor.one",
            "tilt_schedule": "04-01=15,09-01=40",
            "until": "2026-11-20",
        }
    ]
    geom = retrain.configured_geometry(opts)
    frame, _, _ = retrain._pv_frames(geom, weather, audit, opts)
    for sl, tilt in [(slice(0, 6), 40), (slice(12, 18), 65)]:
        fixed = replace(geom, tilt_deg=tilt, tilt_schedule="")
        expected = clear_sky_power_kw(fixed, frame.index[sl])
        np.testing.assert_allclose(frame.historical_clearsky_kw.iloc[sl], expected)
    assert frame.pv_measured_kw.iloc[6:12].isna().all()


def test_mppt_training_keeps_each_arrays_schedule(tmp_path, monkeypatch):
    opts = seasonal()
    times = pd.date_range("2026-05-01", periods=64, freq="h", tz="UTC")
    audit = pd.DataFrame({"pv_measured_kw": 3.0, "pv_filter": "keep"}, index=times)
    power = pd.DataFrame({"sensor.one": 2.0, "sensor.two": 1.0}, index=times)
    captured = []
    monkeypatch.setattr(
        retrain,
        "_fit_pv",
        lambda path, data, cfg, weather: captured.append(pipeline.site_pv_geometry(cfg)),
    )
    mppt.train(tmp_path, opts, audit, None, power)
    assert tuple(captured) == pipeline.site_pv_geometry(opts).arrays


def test_seasonal_shading_compares_correct_daily_plane():
    from tests.test_addon_pv_periods import shading

    opts = dict(site(), panel_tilt_schedule="04-01=85,07-01=15")
    times = pd.date_range("2026-06-15 11:00", periods=32, freq="D", tz="UTC")
    stats = {}
    total = 0
    for sensor, plane in zip(
        ["sensor.one", "sensor.two"], pipeline.site_pv_geometry(opts).arrays, strict=True
    ):
        power = clear_sky_power_kw(plane, times + pd.Timedelta(minutes=30)).to_numpy()
        total += power
        stats[sensor] = [
            {"start": int(t.timestamp() * 1000), "mean": p * 1000}
            for t, p in zip(times, power, strict=True)
        ]
    audit = pd.DataFrame(
        {"pv_filter": "keep", "possible_pv_curtailment": False, "pv_measured_kw": total},
        index=times,
    )
    result = shading.analyze(opts, audit, stats, pipeline._stat_hour)
    assert all(
        a["hours"] > 20 and not any(c["suspect"] for c in a["cells"]) for a in result["arrays"]
    )


def test_snow_uses_hourly_tilt_across_switch():
    from tests.test_addon_snow import snow

    hours = pd.date_range("2026-02-28 21:00", periods=5, freq="h", tz="UTC")
    weather = pd.DataFrame(
        {"snowfall": 0.0, "snow_depth": 0.1, "temperature_2m": 10.0, "shortwave_radiation": 600.0},
        index=hours,
    )
    plane = pipeline.site_pv_geometry(seasonal()).arrays[0]
    cover, _ = snow._coverage(weather, hours[0], 1.0, [(plane.tilt_at, 1)])
    assert cover.iloc[0] - cover.iloc[1] > cover.iloc[1] - cover.iloc[2] > 0


def test_supervisor_stores_and_disables_schedule_without_resetting_fixed_tilt(tmp_path, monkeypatch):
    from tests.test_addon_options import _patch_supervisor

    posted = _patch_supervisor(monkeypatch, tmp_path, site())
    assert pipeline.validate_options({"panel_tilt_schedule": "04-31=30,10-15=60"})
    extras = seasonal()["extra_pv_arrays"]
    pipeline.update_options({"panel_tilt_schedule": RULE, "extra_pv_arrays": extras})
    assert posted["body"]["options"]["panel_tilt_schedule"] == RULE
    assert pipeline.options()["extra_pv_arrays"] == extras
    pipeline.update_options({"panel_tilt_schedule": "", "extra_pv_arrays": site()["extra_pv_arrays"]})
    assert pipeline.site_pv_geometry(pipeline.options()) == pipeline.site_pv_geometry(site())


def test_bad_direct_ha_schedule_is_rejected_but_settings_still_open():
    import settings_lists

    opts = dict(site(), panel_tilt_schedule="04-31=35,10-15=65")
    with pytest.raises(settings_lists.WiringError, match="даты"):
        settings_lists.check_topology(opts)
    rows = pipeline.pv_arrays_report(opts, pd.Timestamp("2026-04-10", tz="UTC"))
    assert rows[0]["tilt_deg"] == opts["panel_tilt_deg"]
