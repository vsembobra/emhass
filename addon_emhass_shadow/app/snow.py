"""Snow on the panels: close the PV forecast until production confirms it is gone.

The PV model has never learned snow: a site sees too few snowy days for that.
A covered array produces nothing under a clear sky the model reads as several
kW, and a reserve planned on that sun is short. So snow is a rule, not a
feature.

An hour in which snow fell (Open-Meteo ``snowfall``) onto a lying cover
(``snow_depth`` at least 1 cm; wet snow melting on bare ground does not count)
is a snowfall event. After a past event every plan hour is closed (zero PV)
until a daylight hour after the snowfall produces at least half of the
snow-free forecast for it, and at least 0.3 kW; a forecast event closes the
plan from its hour on. Only a new snowfall closes again: snow lying on the
ground while the panels produce does not. The covered hours are marked in the
audit and never teach the PV model, its calibration or the nowcast that a
clear sky gives nothing.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import learning
import numpy as np
import pandas as pd

SNOWFALL_MIN_CM = 0.1  # Open-Meteo snowfall, cm over the preceding hour
SNOW_DEPTH_MIN_M = 0.01  # Open-Meteo snow_depth, metres
CONFIRM_SHARE = 0.5  # of the snow-free forecast for the hour
CONFIRM_MIN_KW = 0.3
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


def update(state: dict, weather, audit, log: list[dict], now: datetime) -> dict:
    """The snow state after this run.

    ``last_snowfall_utc``: start of the latest past snowfall hour (kept beyond
    the 48 h weather window); ``confirmed_utc``: the first hour after it that
    proved the panels clear, None while they may be covered;
    ``future_snowfall_utc``: the first snowfall hour from the current one on;
    ``unmeasured``: PV has not been measured since the snowfall, so the
    closure is not applied (see UNMEASURED_HOURS).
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
    return {
        "last_snowfall_utc": last.isoformat() if last is not None else None,
        "confirmed_utc": confirmed.isoformat() if confirmed is not None else None,
        "future_snowfall_utc": future.min().isoformat() if len(future) else None,
        "unmeasured": last is not None and confirmed is None and _unmeasured(audit, last + HOUR, hour),
        **(_evidence(audit, last + HOUR, hour) if last is not None and confirmed is None else {}),
    }


def covered(state: dict | None) -> bool:
    """May the panels be under snow right now?"""
    state = state or {}
    return (
        bool(state.get("last_snowfall_utc"))
        and not state.get("confirmed_utc")
        and not state.get("unmeasured")
    )


def closed_mask(state: dict | None, starts: pd.DatetimeIndex) -> np.ndarray:
    """Plan hours whose PV forecast is closed to zero."""
    starts = pd.DatetimeIndex(starts).tz_convert(UTC)
    if covered(state):
        return np.ones(len(starts), dtype=bool)
    future = _stamp((state or {}).get("future_snowfall_utc"))
    if future is None:
        return np.zeros(len(starts), dtype=bool)
    return np.asarray(starts >= future)


def covered_hours(state: dict | None, index: pd.DatetimeIndex, now: datetime) -> np.ndarray:
    """Past hours the panels were (possibly) covered: the latest snowfall up to
    the confirming hour, or up to now while unconfirmed."""
    index = pd.DatetimeIndex(index).tz_convert(UTC)
    last = _stamp((state or {}).get("last_snowfall_utc"))
    if last is None:
        return np.zeros(len(index), dtype=bool)
    end = _stamp((state or {}).get("confirmed_utc")) or pd.Timestamp(now).tz_convert(UTC).floor("h")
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
