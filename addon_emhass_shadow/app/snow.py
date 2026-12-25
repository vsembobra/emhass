"""Snow on the panels: close the PV forecast until production confirms it is gone.

The PV model has never learned snow: a site sees too few snowy days for that.
A covered array produces nothing under a clear sky the model reads as several
kW, and a reserve planned on that sun is short. So snow is a rule, not a
feature.

An hour in which at least 1 cm of snow fell (Open-Meteo ``snowfall``) onto a
lying cover (``snow_depth`` at least 1 cm; wet snow melting on bare ground
does not count) is a snowfall event: it covers the array in full. From there
the share of the array under snow follows the NREL model (Marion et al. 2013,
``pvlib.snow.coverage_nrel``): while it is warm or bright enough
(air temperature above -irradiance / 80), the snow slides off by
0.197 * sin(tilt) of the array per hour, so steep panels clear in hours and
flat ones in days; frost under an overcast sky keeps it in place. The PV
forecast of every hour is cut by that share, per array for a site with
several tilts. Irradiance is the horizontal one, a little less than a tilted
plane receives in winter: the snow leaves slightly later than in the model.

How deep the snow is cannot be known, so the three scenarios part ways.
The expected one (P50) lets light through the covered share by the depth of
the layer, the snowfall summed since it covered the array: exp(-depth / 1 cm),
with effective depth capped at one e-folding until daylight confirms cover. The pessimistic one (P10) takes the covered array to
give nothing for as long as any snow is left on it. The optimistic one (P90)
is the forecast without snow: it never fell, or it was thin and went at once.

Measured production overrules the model. A daylight hour after the snowfall
that produces at least half of the snow-free forecast for it, and at least
0.3 kW, proves the panels clear at once; two consecutive hours with at least
0.6 kW expected and under a tenth measured prove them still covered, and
the forecast stays closed until production returns. The hours counted as
covered are marked in the audit and never teach the PV model, its calibration
or the nowcast that a clear sky gives nothing.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import learning
import numpy as np
import pandas as pd
from pvlib.snow import coverage_nrel

SNOWFALL_MIN_CM = 1.0  # Open-Meteo snowfall, cm over the preceding hour: covers the array
SNOW_DEPTH_MIN_M = 0.01  # Open-Meteo snow_depth, metres
CONFIRM_SHARE = 0.5  # of the snow-free forecast for the hour
CONFIRM_MIN_KW = 0.3
LIGHT_DEPTH_CM = 1.0  # e-folding depth of the light getting through fresh snow
OPAQUE_CM = 99.0  # a layer of unknown depth: nothing gets through
HELD_MIN_KW = 0.6  # the snow-free forecast an hour needs to prove a cover
HELD_SHARE = 0.1  # ... by producing less than this share of it
DAYLIGHT_DEG = 10.0
# Daylight hours after a snowfall with no measured PV at all (a sensor of one
# inverter unavailable, say) before the closure is given up: nothing could
# ever confirm clear panels, and the forecast would stay at zero for good.
UNMEASURED_HOURS = 6
FILTER = "snow_cover"
STATE_FILE = "snow_state.json"
# What the hour was forecast before the closure; older entries had no closure.
SNOW_FREE_KEYS = ("pv_p50_before_snow", "pv_p50_before_nowcast", "pv_p50_used")
HOUR = pd.Timedelta(hours=1)


def _stamp(value) -> pd.Timestamp | None:
    return None if value in (None, "") else pd.Timestamp(value).tz_convert(UTC)


def snowfall_starts(weather: pd.DataFrame | None) -> pd.DatetimeIndex:
    """Starts of the hours in which snow fell onto a lying cover.

    Snowfall stamped T is the sum over [T-1h, T); snow depth is the instant T.
    """
    if weather is None or "snowfall" not in weather or "snow_depth" not in weather:
        return pd.DatetimeIndex([], tz=UTC)
    fall = pd.to_numeric(weather["snowfall"], errors="coerce")
    depth = pd.to_numeric(weather["snow_depth"], errors="coerce")
    hit = ((fall >= SNOWFALL_MIN_CM) & (depth >= SNOW_DEPTH_MIN_M)).to_numpy()
    return pd.DatetimeIndex(weather.index[hit]).tz_convert(UTC) - HOUR


def _confirming_hour(audit, log, after, before) -> pd.Timestamp | None:
    """First daylight hour in [after, before) whose PV confirms clear panels.

    A curtailed hour counts too: the inverter only throttles what the array
    produces, so the measured value is a lower bound of a working array.
    """
    if audit is None or "pv_measured_kw" not in audit or "solar_elevation_deg" not in audit:
        return None
    index = pd.DatetimeIndex(audit.index).tz_convert(UTC)
    pv = pd.Series(pd.to_numeric(audit["pv_measured_kw"], errors="coerce").to_numpy(), index=index)
    sun = pd.Series(pd.to_numeric(audit["solar_elevation_deg"], errors="coerce").to_numpy(), index=index)
    window = (index >= after) & (index < before) & (sun > DAYLIGHT_DEG).to_numpy()
    for start in index[window].sort_values():
        expected = learning._forecast_before(log, start, SNOW_FREE_KEYS) or 0.0
        if pv[start] >= max(CONFIRM_MIN_KW, CONFIRM_SHARE * expected):
            return start
    return None


def _unmeasured(audit, after, before) -> bool:
    """No PV measurement in any daylight hour of [after, before), over at
    least UNMEASURED_HOURS of them: the closure cannot be judged."""
    if audit is None or "pv_measured_kw" not in audit or "solar_elevation_deg" not in audit:
        return False
    index = pd.DatetimeIndex(audit.index).tz_convert(UTC)
    sun = pd.to_numeric(audit["solar_elevation_deg"], errors="coerce").to_numpy()
    pv = pd.to_numeric(audit["pv_measured_kw"], errors="coerce").to_numpy()
    window = np.asarray((index >= after) & (index < before)) & (sun > DAYLIGHT_DEG)
    return int(window.sum()) >= UNMEASURED_HOURS and not np.isfinite(pv[window]).any()


def _held(audit, log, after, before) -> bool:
    """Do two consecutive eligible daylight hours prove a cover?

    Judged: PV measured and a snow-free forecast of HELD_MIN_KW or more. Both
    must produce under HELD_SHARE of that forecast.
    """
    if audit is None or "pv_measured_kw" not in audit or "solar_elevation_deg" not in audit:
        return False
    index = pd.DatetimeIndex(audit.index).tz_convert(UTC)
    pv = pd.Series(pd.to_numeric(audit["pv_measured_kw"], errors="coerce").to_numpy(), index=index)
    sun = pd.Series(pd.to_numeric(audit["solar_elevation_deg"], errors="coerce").to_numpy(), index=index)
    window = (index >= after) & (index < before) & (sun > DAYLIGHT_DEG).to_numpy()
    if "pv_filter" in audit:
        window &= audit.pv_filter.isin(["keep", "grid_quality", FILTER]).to_numpy()
    if "possible_pv_curtailment" in audit:
        window &= ~audit.possible_pv_curtailment.eq(True).fillna(False).to_numpy(dtype=bool)
    latest = None
    for start in index[window].sort_values()[::-1]:
        expected = learning._forecast_before(log, start, SNOW_FREE_KEYS) or 0.0
        if expected >= HELD_MIN_KW and np.isfinite(pv[start]):
            if not 0 <= pv[start] < HELD_SHARE * expected:
                return False
            if latest is not None:
                return latest - start == HOUR
            latest = start
    return False


def _coverage(weather, start, initial: float, arrays) -> tuple[pd.Series, pd.Series]:
    """Share of the array under snow per hour (indexed by the hour's start),
    from ``start`` to the end of the weather, kWp-weighted over ``arrays``
    [(fixed degrees or tilt_at, kwp)], and the snowfall of those hours (cm). Empty without
    snow data."""
    if weather is None or "snowfall" not in weather or "snow_depth" not in weather:
        return pd.Series(dtype=float), pd.Series(dtype=float)
    index = pd.DatetimeIndex(weather.index).tz_convert(UTC)

    def column(name):
        if name not in weather:
            return pd.Series(np.nan, index=index)
        return pd.Series(pd.to_numeric(weather[name], errors="coerce").to_numpy(), index=index)

    # Open-Meteo stamps hourly sums and means at the END of their hour.
    starts = index[:-1][(index[1:] - index[:-1]) == HOUR]
    starts = starts[starts >= start]
    if not len(starts):
        return pd.Series(dtype=float), pd.Series(dtype=float)
    ends = starts + HOUR
    fall = pd.Series(column("snowfall").reindex(ends).fillna(0.0).to_numpy(), index=starts)
    depth_cm = pd.Series(column("snow_depth").reindex(ends).to_numpy() * 100.0, index=starts)
    light = pd.Series(column("shortwave_radiation").reindex(ends).fillna(0.0).to_numpy(), index=starts)
    # No temperature: nothing says the snow may slide, it stays.
    air = pd.Series(column("temperature_2m").reindex(starts).fillna(-273.0).to_numpy(), index=starts)
    total = sum(kwp for _, kwp in arrays) or 1.0
    cover = sum(
        coverage_nrel(
            fall,
            light,
            air,
            tilt(starts) if callable(tilt) else tilt,
            snow_depth=depth_cm,
            initial_coverage=initial,
            # pvlib compares with ">": an hour of exactly the minimum counts.
            threshold_snowfall=SNOWFALL_MIN_CM - 1e-9,
            threshold_depth=SNOW_DEPTH_MIN_M * 100.0,
        )
        * (kwp / total)
        for tilt, kwp in arrays
    )
    return cover.clip(0.0, 1.0), fall


def _depth(cover: pd.Series, fall: pd.Series, initial: float) -> pd.Series:
    """Depth of the layer on the covered share (cm): the snowfall summed while
    any of it is left, nothing once the array is clear."""
    depth, values = initial, []
    for at in cover.index:
        depth = 0.0 if cover[at] <= 0.0 else depth + float(fall.get(at, 0.0))
        values.append(depth)
    return pd.Series(values, index=cover.index)


def _evidence(audit, after, before) -> dict:
    """What the closure was judged on: daylight hours in [after, before) and
    the best measured PV among them (None: none measured). For the report."""
    if audit is None or "pv_measured_kw" not in audit or "solar_elevation_deg" not in audit:
        return {"daylight_hours": 0, "best_kw": None}
    index = pd.DatetimeIndex(audit.index).tz_convert(UTC)
    sun = pd.to_numeric(audit["solar_elevation_deg"], errors="coerce").to_numpy()
    pv = pd.to_numeric(audit["pv_measured_kw"], errors="coerce").to_numpy()
    window = np.asarray((index >= after) & (index < before)) & (sun > DAYLIGHT_DEG)
    seen = pv[window][np.isfinite(pv[window])]
    return {
        "daylight_hours": int(window.sum()),
        "best_kw": round(float(seen.max()), 3) if len(seen) else None,
    }


def update(
    state: dict, weather, audit, log: list[dict], now: datetime, arrays=((30.0, 1.0),)
) -> dict:
    """The snow state after this run; ``arrays`` is [(tilt_deg, kwp)] of the site.

    ``last_snowfall_utc``: start of the latest past snowfall hour (kept beyond
    the 48 h weather window); ``confirmed_utc``: the first hour after it that
    proved the panels clear, None while they may be covered;
    ``future_snowfall_utc``: the first snowfall hour from the current one on;
    ``unmeasured``: PV has not been measured since the snowfall, so the
    closure is not applied (see UNMEASURED_HOURS); ``held``: production
    proves the panels still covered; ``depth_cm`` / ``plan_depth_cm``: the
    depth of the layer on the covered share; ``cleared_utc``: the hour the model had
    the snow gone; ``plan_from_utc`` / ``plan_coverage``: the share of the
    array under snow per hour from the current one on (absent: none);
    ``coverage_utc`` / ``coverage``: that share at the current hour, where
    the next run picks the model up.
    """
    hour = pd.Timestamp(now).tz_convert(UTC).floor("h")
    events = snowfall_starts(weather)
    past, future = events[events < hour], events[events >= hour]
    last = _stamp(state.get("last_snowfall_utc"))
    confirmed = _stamp(state.get("confirmed_utc"))
    if len(past) and (last is None or past.max() > last):
        last, confirmed = past.max(), None  # new snow: earlier proof no longer holds
    if last is not None and confirmed is None:
        confirmed = _confirming_hour(audit, log, last + HOUR, hour)
    open_event = last is not None and confirmed is None
    unmeasured = open_event and _unmeasured(audit, last + HOUR, hour)
    held = open_event and not unmeasured and _held(audit, log, last + HOUR, hour)
    # Where the model starts: the previous run's hour and share, else the
    # start of the weather (covered if an event is open, as before the model).
    anchor = _stamp(state.get("coverage_utc"))
    first = pd.DatetimeIndex(weather.index).tz_convert(UTC).min() if weather is not None and len(weather) else hour
    if anchor is not None and first <= anchor <= hour:
        begin, initial = anchor, float(state.get("coverage") or 0.0)
        # A state saved before the depth was tracked: take the layer for opaque.
        deep = float(state.get("depth_cm", OPAQUE_CM)) if initial > 0.0 else 0.0
    else:
        begin, initial = min(first, hour), 1.0 if open_event else 0.0
        # Snow from before this weather begins: its depth is unknown.
        deep = OPAQUE_CM if open_event and last < begin else 0.0
    if confirmed is not None and confirmed + HOUR > begin:
        begin, initial, deep = min(confirmed + HOUR, hour), 0.0, 0.0  # proven clear
    if unmeasured:
        begin, initial, deep = hour, 0.0, 0.0  # nothing to judge the past on
    cover, fall = _coverage(weather, begin, initial, arrays)
    if weather is None or "snowfall" not in weather or "snow_depth" not in weather:
        # No snow data in this weather: an open event stays closed until proven.
        cover = pd.Series(1.0 if open_event and not unmeasured else 0.0, index=[hour])
        fall, deep = pd.Series(0.0, index=[hour]), OPAQUE_CM
    depth = _depth(cover, fall, deep)
    if held:
        cover[cover.index >= hour] = 1.0
        depth[depth.index >= hour] = OPAQUE_CM
    cleared = None
    if open_event and not held and not unmeasured:
        gone = cover[(cover.index > last) & (cover.index <= hour) & (cover <= 0.0)]
        cleared = gone.index.min() if len(gone) else None
    ahead = cover[cover.index >= hour]
    current = float(ahead.iloc[0]) if len(ahead) else 0.0
    deep_ahead = depth[depth.index >= hour]
    result = {
        "last_snowfall_utc": last.isoformat() if last is not None else None,
        "confirmed_utc": confirmed.isoformat() if confirmed is not None else None,
        "future_snowfall_utc": future.min().isoformat() if len(future) else None,
        "unmeasured": bool(unmeasured),
        "held": bool(held),
        "cleared_utc": cleared.isoformat() if cleared is not None else None,
        "coverage_utc": hour.isoformat(),
        "coverage": round(current, 3),
        "depth_cm": round(float(deep_ahead.iloc[0]), 2) if len(deep_ahead) else 0.0,
        **(_evidence(audit, last + HOUR, hour) if open_event else {}),
    }
    if (ahead > 0.0).any():
        result["plan_from_utc"] = hour.isoformat()
        result["plan_coverage"] = [round(float(v), 3) for v in ahead]
        result["plan_depth_cm"] = [round(float(v), 2) for v in deep_ahead]
    return result


def covered(state: dict | None) -> bool:
    """May the panels be under snow right now?"""
    state = state or {}
    return (
        bool(state.get("last_snowfall_utc"))
        and not state.get("confirmed_utc")
        and not state.get("unmeasured")
        and not state.get("cleared_utc")
    )


def factor(state: dict | None, starts: pd.DatetimeIndex, quantile: str = "p50") -> np.ndarray:
    """What is left of the PV forecast per plan hour in one scenario.

    "p50": the clear share plus the light through the layer on the covered
    one; "p10": nothing while any snow is left on the array; "p90": no snow
    at all, unless production proved the cover. Hours beyond the stored ones
    keep the last value.
    """
    starts = pd.DatetimeIndex(starts).tz_convert(UTC)
    state = state or {}
    shares = state.get("plan_coverage")
    begin = _stamp(state.get("plan_from_utc"))
    if not shares or begin is None:
        return np.ones(len(starts))
    at = np.clip(((starts - begin) / HOUR).astype(int), 0, len(shares) - 1)
    share = np.asarray(shares, dtype=float)[at]
    depths = state.get("plan_depth_cm") or [OPAQUE_CM] * len(shares)  # a state without depths
    through = np.exp(-np.asarray(depths, dtype=float)[np.clip(at, 0, len(depths) - 1)] / LIGHT_DEPTH_CM)
    through = np.where(through < 0.01, 0.0, through)  # nothing to speak of
    if quantile == "p10":
        left = np.where(share > 0.0, 0.0, 1.0)
    elif quantile == "p90":
        left = np.zeros(len(starts)) if state.get("held") else np.ones(len(starts))
    else:
        if not state.get("held"):
            # Forecast snowfall alone cannot establish an opaque layer on the glass.
            through = np.maximum(through, np.exp(-1.0))
        left = 1.0 - share * (1.0 - through)
    return np.where(starts < begin, 1.0, np.clip(left, 0.0, 1.0))


def covered_hours(state: dict | None, index: pd.DatetimeIndex, now: datetime) -> np.ndarray:
    """Past hours the panels were (possibly) covered: the latest snowfall up to
    the confirming hour, or up to now while unconfirmed."""
    index = pd.DatetimeIndex(index).tz_convert(UTC)
    last = _stamp((state or {}).get("last_snowfall_utc"))
    if last is None:
        return np.zeros(len(index), dtype=bool)
    end = (
        _stamp((state or {}).get("confirmed_utc"))
        or _stamp((state or {}).get("cleared_utc"))
        or pd.Timestamp(now).tz_convert(UTC).floor("h")
    )
    return np.asarray((index >= last) & (index < end))


def mark_audit(audit: pd.DataFrame, state: dict | None, now: datetime) -> tuple[pd.DataFrame, int]:
    """Covered PV-usable hours get pv_filter "snow_cover"; returns (audit, rows changed)."""
    if audit is None or audit.empty or "pv_filter" not in audit:
        return audit, 0
    usable = audit["pv_filter"].isin(["keep", "grid_quality"]).to_numpy()
    hit = covered_hours(state, audit.index, now) & usable
    if not hit.any():
        return audit, 0
    audit = audit.copy()
    audit.loc[hit, "pv_filter"] = FILTER
    return audit, int(hit.sum())


def load_state(path: Path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(path: Path, state: dict) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
