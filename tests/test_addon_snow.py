"""Snow on the panels closes the PV forecast until production confirms it is gone."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import time_machine

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import learning  # noqa: E402
import snow  # noqa: E402

NOW = datetime(2026, 12, 10, 12, 20, tzinfo=UTC)
HOUR = pd.Timestamp(NOW).floor("h")


def _h(offset: int) -> pd.Timestamp:
    return HOUR + pd.Timedelta(hours=offset)


def _weather(snowfall=None, depth_m=0.05):
    """Open-Meteo frame: 48 h back, 48 h ahead; snowfall stamped at the hour's END."""
    index = pd.date_range(_h(-48), _h(48), freq="h")
    frame = pd.DataFrame({"snowfall": 0.0, "snow_depth": depth_m}, index=index)
    for start, cm in (snowfall or {}).items():
        frame.loc[start + pd.Timedelta(hours=1), "snowfall"] = cm
    return frame


def _audit(pv: dict, elevation=30.0, start=-30):
    index = pd.date_range(_h(start), _h(-1), freq="h")
    return pd.DataFrame(
        {
            "pv_measured_kw": [pv.get(i, 0.0) for i in index],
            "pv_filter": "keep",
            "solar_elevation_deg": elevation,
        },
        index=index,
    )


def _log(p50=2.0, extra=None):
    issue = NOW - timedelta(hours=30)
    starts = pd.date_range(pd.Timestamp(issue).floor("h"), periods=60, freq="h")
    flat = np.full(60, p50)
    entry = learning.log_entry(issue, starts, (flat, flat, flat), "model", (flat, flat, flat), "model")
    entry.update(extra or {})
    return [entry]


def test_snowfall_on_a_lying_cover_is_an_event():
    events = snow.snowfall_starts(_weather({_h(-5): 1.0}))
    assert list(events) == [_h(-5)]


def test_snow_that_melts_on_bare_ground_is_not_an_event():
    assert snow.snowfall_starts(_weather({_h(-5): 1.0}, depth_m=0.0)).empty


def test_a_weather_model_without_snow_data_never_closes():
    weather = _weather().drop(columns=["snowfall", "snow_depth"])
    state = snow.update({}, weather, _audit({}), _log(), NOW)
    assert not (snow.factor(state, pd.date_range(HOUR, periods=4, freq="h")) <= 0.0).any()


def test_past_snow_without_production_closes_every_plan_hour():
    state = snow.update({}, _weather({_h(-5): 1.0}), _audit({}), _log(), NOW)
    assert snow.covered(state)
    assert (snow.factor(state, pd.date_range(HOUR, periods=48, freq="h")) <= 0.0).all()


def test_production_after_the_snow_reopens_the_forecast():
    # Half of the snow-free forecast (2 kW) two hours after the snowfall.
    state = snow.update({}, _weather({_h(-5): 1.0}), _audit({_h(-3): 1.0}), _log(), NOW)
    assert not snow.covered(state)
    assert state["confirmed_utc"] == _h(-3).isoformat()
    assert not (snow.factor(state, pd.date_range(HOUR, periods=48, freq="h")) <= 0.0).any()


def test_weak_production_does_not_reopen():
    state = snow.update({}, _weather({_h(-5): 1.0}), _audit({_h(-3): 0.9}), _log(), NOW)
    assert snow.covered(state)


def test_production_is_judged_against_the_forecast_before_the_snow_closure():
    # The logged plan was already closed (zero); the snow-free forecast is what counts.
    log = _log(extra={"pv_p50_before_snow": [4.0] * 60, "pv_p50_used": [0.0] * 60})
    state = snow.update({}, _weather({_h(-5): 1.0}), _audit({_h(-3): 1.5}), log, NOW)
    assert snow.covered(state)


def test_a_dull_day_reopens_on_the_absolute_minimum():
    state = snow.update({}, _weather({_h(-5): 1.0}), _audit({_h(-3): 0.3}), _log(p50=0.2), NOW)
    assert not snow.covered(state)


def test_production_at_night_or_dawn_does_not_count():
    state = snow.update(
        {}, _weather({_h(-5): 1.0}), _audit({_h(-3): 3.0}, elevation=5.0), _log(), NOW
    )
    assert snow.covered(state)


def test_production_before_or_during_the_snowfall_does_not_count():
    state = snow.update(
        {}, _weather({_h(-5): 1.0}), _audit({_h(-6): 3.0, _h(-5): 3.0}), _log(), NOW
    )
    assert snow.covered(state)


def test_forecast_snowfall_reduces_from_its_hour():
    state = snow.update({}, _weather({_h(10): 10.0}), _audit({}), _log(), NOW)
    assert not snow.covered(state)
    mask = snow.factor(state, pd.date_range(HOUR, periods=48, freq="h")) < 1.0
    assert not mask[:10].any() and mask[10:].all()


def test_snow_falling_this_hour_reduces_from_now():
    state = snow.update({}, _weather({_h(0): 10.0}), _audit({}), _log(), NOW)
    factor = snow.factor(state, pd.date_range(HOUR, periods=3, freq="h"))
    assert ((0 < factor) & (factor < 1)).all()


def test_the_closure_outlives_the_weather_window():
    # The snowfall left the 48 h weather window; the stored state remembers it.
    state = {"last_snowfall_utc": _h(-60).isoformat(), "confirmed_utc": None}
    state = snow.update(state, _weather(), _audit({}), _log(), NOW)
    assert snow.covered(state)


def test_lying_snow_alone_does_not_close_again_after_confirmation():
    state = {"last_snowfall_utc": _h(-60).isoformat(), "confirmed_utc": _h(-40).isoformat()}
    state = snow.update(state, _weather(depth_m=0.3), _audit({}), _log(), NOW)
    assert not snow.covered(state)


def test_new_snowfall_after_confirmation_closes_again():
    state = {"last_snowfall_utc": _h(-60).isoformat(), "confirmed_utc": _h(-40).isoformat()}
    state = snow.update(state, _weather({_h(-4): 2.0}), _audit({}), _log(), NOW)
    assert snow.covered(state)
    assert state["last_snowfall_utc"] == _h(-4).isoformat()


def test_covered_hours_run_from_the_snowfall_to_the_confirmation():
    index = pd.date_range(_h(-8), _h(-1), freq="h")
    open_state = {"last_snowfall_utc": _h(-5).isoformat(), "confirmed_utc": None}
    assert list(index[snow.covered_hours(open_state, index, NOW)]) == list(
        pd.date_range(_h(-5), _h(-1), freq="h")
    )
    closed_state = {"last_snowfall_utc": _h(-5).isoformat(), "confirmed_utc": _h(-2).isoformat()}
    assert list(index[snow.covered_hours(closed_state, index, NOW)]) == [_h(-5), _h(-4), _h(-3)]


def test_marking_takes_covered_daylight_hours_out_of_pv_training():
    audit = _audit({}, start=-8)
    audit["pv_filter"] = ["keep", "keep", "keep", "possible_curtailment", "grid_quality",
                          "keep", "keep", "keep"]
    audit.loc[_h(-1), "solar_elevation_deg"] = 5.0
    audit.loc[_h(-1), "pv_filter"] = "outside_daylight"
    state = {"last_snowfall_utc": _h(-5).isoformat(), "confirmed_utc": _h(-2).isoformat()}
    marked, changed = snow.mark_audit(audit, state, NOW)
    assert changed == 2  # the -4 grid_quality hour and the -3 keep hour; -5 is curtailed
    assert marked.loc[_h(-4), "pv_filter"] == "snow_cover"
    assert marked.loc[_h(-3), "pv_filter"] == "snow_cover"
    assert marked.loc[_h(-5), "pv_filter"] == "possible_curtailment"
    assert marked.loc[_h(-2), "pv_filter"] == "keep"
    assert not learning.pv_target_mask(marked)[[_h(-4), _h(-3)]].any()
    assert snow.mark_audit(marked, state, NOW)[1] == 0  # idempotent


# -- the planning run ---------------------------------------------------------

import pipeline  # noqa: E402

from tests.test_addon_pipeline_run import fake_site  # noqa: E402, F401


# The simulated snowfall must occur at night. Daylight readings prove the panels clear.
@time_machine.travel(datetime(2026, 12, 21, 2, tzinfo=UTC), tick=False)
def test_fresh_snow_preserves_expected_sun_but_no_pessimistic_sun(fake_site, monkeypatch):  # noqa: F811
    clear_sky = pipeline.archive_weather

    def snowy(site):
        weather, name, stale = clear_sky(site)
        # Hard frost: the snow cannot slide off, whatever the tilt.
        weather = weather.assign(snow_depth=0.2, snowfall=0.0, temperature_2m=-15.0)
        weather.iloc[40, weather.columns.get_loc("snowfall")] = 10.0  # eight hours ago: a deep layer
        return weather, name, stale

    monkeypatch.setattr(pipeline, "archive_weather", snowy)
    report = pipeline.run()
    assert report["data"]["snow"]["covered"] is True
    assert report["data"]["snow"]["closed_hours"] == 0
    assert report["data"]["snow"]["loss_pct"] == 63
    assert max(report["hourly"]["pv_p50_kw"]) > 0.0
    assert max(report["hourly"]["pv_p10_kw"]) == 0.0
    assert "Снег на панелях" in report["notification"]
    [entry] = learning.read_forecast_log(fake_site["data"] / "forecast_log.jsonl")
    assert max(entry["pv_p50_before_snow"]) > 0.0  # the snow-free forecast, for the reopening


def test_a_run_without_snow_data_is_unchanged(fake_site):  # noqa: F811
    report = pipeline.run()
    assert report["data"]["snow"]["covered"] is False
    assert report["data"]["snow"]["closed_hours"] == 0
    assert max(report["hourly"]["pv_p50_kw"]) > 0.0


def test_snow_without_any_pv_measurement_does_not_close_for_good():
    """A PV sensor of one inverter unavailable: the summed measurement is
    empty, nothing can ever confirm clear panels, and the forecast would stay
    at zero. After a day's worth of unmeasured daylight the closure is given up."""
    audit = _audit({})
    audit["pv_measured_kw"] = np.nan
    state = snow.update({}, _weather({_h(-20): 1.0}), audit, _log(), NOW)
    assert state["unmeasured"] and not snow.covered(state)
    assert not (snow.factor(state, pd.date_range(HOUR, periods=48, freq="h")) <= 0.0).any()
    # Too few unmeasured hours yet: still closed, as before.
    state = snow.update({}, _weather({_h(-4): 1.0}), audit, _log(), NOW)
    assert not state["unmeasured"] and snow.covered(state)
    # Measured and producing nothing is real evidence of a covered array.
    state = snow.update({}, _weather({_h(-20): 1.0}), _audit({}), _log(), NOW)
    assert not state["unmeasured"] and snow.covered(state)


def test_the_state_says_what_the_closure_was_judged_on():
    """Snow in the evening: no daylight hour has passed yet, so nothing could
    confirm; after a dull day the best measured hour is reported."""
    night = snow.update({}, _weather({_h(-3): 1.0}), _audit({}, elevation=0.0), _log(), NOW)
    assert snow.covered(night) and night["daylight_hours"] == 0 and night["best_kw"] is None
    dull = snow.update({}, _weather({_h(-8): 1.0}), _audit({_h(-3): 0.2}), _log(), NOW)
    assert snow.covered(dull) and dull["daylight_hours"] == 7 and dull["best_kw"] == 0.2
    clear = snow.update({}, _weather({_h(-8): 1.0}), _audit({_h(-3): 1.5}), _log(), NOW)
    assert not snow.covered(clear) and "best_kw" not in clear


def _mild(snowfall, temperature=2.0, radiation=0.0):
    """Weather with what the sliding needs: air temperature and irradiance."""
    return _weather(snowfall).assign(temperature_2m=temperature, shortwave_radiation=radiation)


def _share(state, hours_ahead):
    """Share of the array under snow at that hour, as the state has it."""
    return (state.get("plan_coverage") or [0.0] * 200)[hours_ahead]


def test_steep_panels_shed_the_snow_sooner_than_flat_ones():
    """Above freezing the snow slides off by 0.197 * sin(tilt) of the array an hour."""
    night = _audit({}, elevation=0.0)
    steep = snow.update({}, _mild({_h(-2): 2.0}), night, _log(), NOW, [(60.0, 5.0)])
    flat = snow.update({}, _mild({_h(-2): 2.0}), night, _log(), NOW, [(10.0, 5.0)])
    assert 0.0 < _share(steep, 0) < _share(flat, 0) < 1.0
    assert _share(steep, 6) == 0.0 and _share(flat, 6) > 0.5
    # The forecast is cut by the share, not closed.
    assert not (snow.factor(steep, pd.date_range(HOUR, periods=4, freq="h")) <= 0.0).any()


def test_frost_under_a_dark_sky_keeps_the_snow_and_sun_releases_it():
    night = _audit({}, elevation=0.0)
    frost = snow.update({}, _mild({_h(-2): 2.0}, temperature=-5.0), night, _log(), NOW, [(45.0, 5.0)])
    assert _share(frost, 0) == 1.0 and _share(frost, 24) == 1.0
    # -5 C under 500 W/m2 is above -500/80: the sun starts the slide.
    sunny = snow.update({}, _mild({_h(-2): 2.0}, -5.0, 500.0), night, _log(), NOW, [(45.0, 5.0)])
    assert _share(sunny, 12) == 0.0


def test_light_snow_does_not_cover_the_panels():
    state = snow.update({}, _mild({_h(-2): 0.4, _h(-1): 0.4}, -5.0), _audit({}), _log(), NOW)
    assert not snow.covered(state) and state["last_snowfall_utc"] is None
    assert snow.factor(state, pd.date_range(HOUR, periods=48, freq="h")).min() == 1.0


def test_arrays_of_different_tilt_are_weighted_by_their_power():
    night = _audit({}, elevation=0.0)
    both = snow.update({}, _mild({_h(-2): 2.0}), night, _log(), NOW, [(60.0, 3.0), (10.0, 1.0)])
    steep = snow.update({}, _mild({_h(-2): 2.0}), night, _log(), NOW, [(60.0, 1.0)])
    flat = snow.update({}, _mild({_h(-2): 2.0}), night, _log(), NOW, [(10.0, 1.0)])
    assert _share(both, 3) == pytest.approx(0.75 * _share(steep, 3) + 0.25 * _share(flat, 3), abs=2e-3)


def test_production_overrules_the_model_both_ways():
    # The model still has snow on flat panels, but they produce: clear at once.
    producing = snow.update({}, _mild({_h(-8): 2.0}), _audit({_h(-3): 1.5}), _log(), NOW, [(10.0, 5.0)])
    assert producing["confirmed_utc"] and "plan_coverage" not in producing
    # The model has steep panels clear, but an hour that should have given
    # 2 kW gave nothing: still covered, closed until production returns.
    dead = snow.update({}, _mild({_h(-20): 2.0}, 5.0), _audit({}), _log(), NOW, [(60.0, 5.0)])
    assert dead["held"] and snow.covered(dead)
    assert (snow.factor(dead, pd.date_range(HOUR, periods=48, freq="h")) <= 0.0).all()


def test_the_model_clearing_ends_the_covered_hours():
    """Once the snow is gone by the model (and nothing proves a cover), the
    hours after it teach the PV model again."""
    weak = _log(p50=0.4)  # too little expected sun to prove anything either way
    state = snow.update({}, _mild({_h(-20): 2.0}, 5.0), _audit({}), weak, NOW, [(60.0, 5.0)])
    assert state["cleared_utc"] and not state["held"] and not snow.covered(state)
    hours = snow.covered_hours(state, pd.date_range(_h(-24), _h(-1), freq="h"), NOW)
    assert hours.any() and not hours[-1]


def test_the_next_run_picks_the_model_up_where_this_one_left_it():
    night = _audit({}, elevation=0.0)
    first = snow.update({}, _mild({_h(-2): 2.0}), night, _log(), NOW, [(30.0, 5.0)])
    later = NOW + timedelta(hours=3)
    # A newer weather vintage that no longer shows the snowfall of the past.
    second = snow.update(first, _mild({}), night, _log(), later, [(30.0, 5.0)])
    assert second["coverage"] == pytest.approx(_share(first, 3), abs=2e-3)


def _left(state, quantile, hours_ahead=0):
    return snow.factor(state, pd.DatetimeIndex([_h(hours_ahead)]), quantile)[0]


def test_the_depth_of_the_snow_is_unknown_so_the_scenarios_part_ways():
    """Frost keeps the array covered. Pessimistic: nothing. Optimistic: no
    snow at all. Expected: what gets through the layer, by its depth."""
    night = _audit({}, elevation=0.0)
    thin = snow.update({}, _mild({_h(-2): 1.0}, -5.0), night, _log(), NOW, [(45.0, 5.0)])
    deep = snow.update({}, _mild({_h(-3): 3.0, _h(-2): 3.0}, -5.0), night, _log(), NOW, [(45.0, 5.0)])
    assert thin["depth_cm"] == 1.0 and deep["depth_cm"] == 6.0
    assert _left(thin, "p10") == 0.0 and _left(deep, "p10") == 0.0
    assert _left(thin, "p90") == 1.0 and _left(deep, "p90") == 1.0
    assert _left(thin, "p50") == pytest.approx(np.exp(-1.0), abs=1e-3)  # about a third
    assert _left(deep, "p50") == pytest.approx(np.exp(-1.0))
    # More snow on a covered array thickens the layer, also below the covering rate.
    more = snow.update({}, _mild({_h(-2): 1.0, _h(-1): 0.5}, -5.0), night, _log(), NOW, [(45.0, 5.0)])
    assert more["depth_cm"] == 1.5


def test_the_pessimistic_scenario_returns_when_the_snow_is_gone():
    night = _audit({}, elevation=0.0)
    state = snow.update({}, _mild({_h(-2): 2.0}), night, _log(), NOW, [(60.0, 5.0)])
    assert _left(state, "p10", 0) == 0.0 and 0.0 < _left(state, "p50", 0) < 1.0
    assert _left(state, "p10", 6) == 1.0 and _left(state, "p50", 6) == 1.0


def test_proven_cover_closes_every_scenario():
    dead = snow.update({}, _mild({_h(-20): 2.0}, 5.0), _audit({}), _log(), NOW, [(60.0, 5.0)])
    assert dead["held"]
    assert [_left(dead, q) for q in ("p10", "p50", "p90")] == [0.0, 0.0, 0.0]


def test_curtailment_does_not_confirm_opaque_snow():
    audit = _audit({}).assign(pv_filter="possible_curtailment")
    state = snow.update({}, _weather({_h(-5): 10.0}), audit, _log(), NOW)
    assert not state["held"]
    assert _left(state, "p10") == 0 < _left(state, "p50") < _left(state, "p90")
