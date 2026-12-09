"""Ensemble spread: a wider PV band in the hours the weather members disagree.

The PV model gives each hour a P10-P90 band learned from the past; it cannot
know that today's weather is unusually uncertain. The ECMWF ensemble (51
variants of the same forecast) can: where its members disagree about the
radiation, a cloud deck may or may not arrive. Open-Meteo keeps no history of
ensemble forecasts issued in advance, so this cannot be trained beforehand.
Every run logs the member spread of each plan hour; once the add-on has a
week of its own measured hours, a widening strength k is chosen on the older
half and checked on the newer half. Only a clear gain on the newer half
switches it on; until then, and whenever it stops helping, the band stays as
it was.

The half-widths of the band are scaled by (spread / typical spread) ** k,
bounded, around an unchanged P50: hours with an unusual spread get a wider
band, calm hours a narrower one.
"""

from __future__ import annotations

import json
import urllib.parse
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import data_store
import learning
import numpy as np
import pandas as pd

URL = "https://ensemble-api.open-meteo.com/v1/ensemble"
MODEL = "ecmwf_ifs025"  # global, 51 members, a new run every 6 h
CACHE_FILE = "ensemble_radiation.json"
REFRESH = pd.Timedelta(hours=3)  # one request weighs ~4 calls of the free tier
MAX_AGE = pd.Timedelta(hours=12)  # offline: an older download no longer fits the plan
NIGHT_WM2 = 20.0  # member mean below this: no meaningful spread
SPREAD_FLOOR_WM2 = 50.0  # keeps dawn and dusk from dividing by almost nothing
K_GRID = (0.0, 0.25, 0.5, 0.75, 1.0, 1.5)
FACTOR_BOUNDS = (0.5, 2.5)
MIN_DAYS = 7  # measured days before the first verdict
MIN_GAIN = 0.01  # P10/P90 loss on the newer half must drop by at least 1 %
# ... and steadily: the mean per-hour gain at least this many standard errors
# above zero. A 1 % gain alone came by chance in ~20 % of simulated weeks
# whose spread said nothing about the error; with the t test in ~1 %.
MIN_T = 2.0
WINDOW_DAYS = learning.CHECK_WINDOW_DAYS
HOUR = pd.Timedelta(hours=1)


def url(site: dict) -> str:
    query = urllib.parse.urlencode(
        {
            "latitude": site["latitude"],
            "longitude": site["longitude"],
            "hourly": "shortwave_radiation",
            "models": MODEL,
            "past_hours": 2,
            "forecast_hours": 50,
            "timezone": "UTC",
            "timeformat": "unixtime",
        }
    )
    return f"{URL}?{query}"


def _location(site: dict) -> dict:
    return {"latitude": float(site["latitude"]), "longitude": float(site["longitude"])}


def cached_payload(path: Path, now: datetime, fetch: Callable[[str], str], site: dict) -> dict | None:
    """The ensemble download in force: the stored one while under three hours
    old, else a fresh one; offline, the stored one while under twelve hours.
    A download made for another site location is never used."""
    now = pd.Timestamp(now).tz_convert(UTC)
    here = _location(site)
    stored, age = None, None
    try:
        cached = data_store.read_json(path)
        if cached.get("location") == here:
            stored = cached["payload"]
            age = now - pd.Timestamp(cached["fetched_utc"]).tz_convert(UTC)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    if stored is not None and pd.Timedelta(0) <= age < REFRESH:
        return stored
    try:
        payload = json.loads(fetch(url(site)))
        payload["hourly"]["time"]  # noqa: B018 - a reply without hours is no download
    except (OSError, ValueError, KeyError, TypeError):
        return stored if stored is not None and pd.Timedelta(0) <= age < MAX_AGE else None
    data_store.write_json(path, {"fetched_utc": now.isoformat(), "location": here, "payload": payload})
    return payload


def spread(payload: dict | None, starts: pd.DatetimeIndex) -> np.ndarray:
    """Relative member spread of each hour: (P90 - P10) / (mean + floor).

    Radiation stamped T is the mean over [T-1h, T): the hour starting at H
    reads the stamp H+1h, as the PV model does. NaN at night and where the
    download has no value.
    """
    starts = pd.DatetimeIndex(starts).tz_convert(UTC)
    out = np.full(len(starts), np.nan)
    if not payload:
        return out
    hourly = payload.get("hourly") or {}
    columns = [k for k in hourly if k == "shortwave_radiation" or k.startswith("shortwave_radiation_member")]
    if not columns or "time" not in hourly:
        return out
    stamps = pd.to_datetime(hourly["time"], unit="s", utc=True)
    members = pd.DataFrame(
        {k: pd.to_numeric(pd.Series(hourly[k]), errors="coerce").to_numpy(dtype=float) for k in columns},
        index=stamps,
    ).reindex(starts + HOUR)
    values = members.to_numpy(dtype=float)
    complete = ~np.isnan(values).any(axis=1)
    if not complete.any():
        return out
    rows = values[complete]
    mean = rows.mean(axis=1)
    relative = (np.quantile(rows, 0.9, axis=1) - np.quantile(rows, 0.1, axis=1)) / (mean + SPREAD_FLOOR_WM2)
    relative[mean < NIGHT_WM2] = np.nan
    out[complete] = relative
    return out


def _factor(spread_values, k: float, ref: float | None) -> np.ndarray:
    values = np.asarray(spread_values, dtype=float)
    if not k or not ref:
        return np.ones(len(values))
    factor = np.clip((np.maximum(values, 0.0) / ref) ** k, *FACTOR_BOUNDS)
    return np.where(np.isnan(values), 1.0, factor)


def widen(p10, p50, p90, spread_values, model: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Scale both half-widths around the unchanged P50 by the spread factor."""
    p10, p50, p90 = (np.asarray(v, dtype=float) for v in (p10, p50, p90))
    factor = _factor(spread_values, float(model.get("k") or 0.0), model.get("ref"))
    low = np.clip(p50 - factor * np.maximum(p50 - p10, 0.0), 0.0, None)
    high = p50 + factor * np.maximum(p90 - p50, 0.0)
    return low, p50, high


def _row_loss(rows: pd.DataFrame, k: float, ref: float) -> np.ndarray:
    """P10/P90 pinball loss of each row after widening with strength k."""
    low, _, high = widen(rows["before_p10"], rows["before_p50"], rows["before_p90"], rows["spread"], {"k": k, "ref": ref})
    actual = rows["actual"].to_numpy(dtype=float)
    return (learning.pinball(actual, low, 0.1) + learning.pinball(actual, high, 0.9)) / 2


def fit(pairs: pd.DataFrame) -> dict:
    """Widening strength from logged pairs (columns of learning.stage_pairs).

    k is chosen on the older half of the measured days and kept only if it
    lowers the P10/P90 loss of the newer half by MIN_GAIN, steadily (MIN_T):
    the gain is averaged per measured hour, as an hour is paired with the
    forecasts of several runs.
    """
    rows = pairs[np.isfinite(pd.to_numeric(pairs["spread"], errors="coerce"))] if len(pairs) else pairs
    days = sorted(pd.DatetimeIndex(rows["start"]).normalize().unique()) if len(rows) else []
    model = {"status": "collecting", "k": 0.0, "ref": None, "days": len(days), "min_days": MIN_DAYS, "gain": None}
    if len(days) < MIN_DAYS:
        return model
    rows = rows.astype({"spread": float, "actual": float})
    ref = float(np.median(rows["spread"]))
    if ref <= 0:
        return dict(model, status="off")
    newer = pd.DatetimeIndex(rows["start"]).normalize() >= days[len(days) // 2]
    older_rows, newer_rows = rows[~newer], rows[newer]
    k = min(K_GRID, key=lambda value: (float(np.mean(_row_loss(older_rows, value, ref))), value))
    base = _row_loss(newer_rows, 0.0, ref)
    better = base - _row_loss(newer_rows, k, ref)
    gain = float(np.mean(better)) / max(float(np.mean(base)), learning.EPS) if k else 0.0
    t_value = learning.steady_t(better, newer_rows["start"]) if k else 0.0
    on = k > 0 and gain >= MIN_GAIN and t_value >= MIN_T
    return dict(
        model,
        status="on" if on else "off",
        k=k if on else 0.0,
        k_tested=k,
        ref=round(ref, 4),
        gain=round(gain, 4),
        t=round(min(t_value, 99.0), 2),
    )


def learn(log: list[dict], audit: pd.DataFrame, now: datetime) -> dict:
    """The widening in force, fitted on the band the ensemble stage received."""
    actual = learning._utc_actual(learning.actual_series(audit, "pv"))
    since = pd.Timestamp(now).tz_convert(UTC) - pd.Timedelta(days=WINDOW_DAYS)
    return fit(learning.stage_pairs(log, actual, "ensemble", since, changed_only=False))
