"""Solcast rooftop forecasts, in the shadow only.

Fetched within a daily call budget (the free Hobbyist plan allows about ten
calls a day, shared with any other Solcast user of the same key), stored
without the key, and logged next to our forecast so the two can be compared
against the measured PV. Nothing here reaches the plan.
"""

from __future__ import annotations

import json
import urllib.error
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

import data_store
import pandas as pd

CACHE_FILE = "solcast_cache.json"
URL = "https://api.solcast.com.au/rooftop_sites/{roof}/forecasts?format=json&hours=48"
DEFAULT_DAILY_CALLS = 4
MAX_AGE = timedelta(hours=36)  # an older stored forecast is not logged
HOUR = pd.Timedelta(hours=1)


def rooftop_ids(raw: str | None) -> list[str]:
    """Rooftop IDs from a comma-separated setting, in the order given."""
    return [part.strip() for part in (raw or "").split(",") if part.strip()]


def _rows(body: str) -> list[dict]:
    """A reply's forecast rows, checked: a malformed reply raises ValueError."""
    rows = json.loads(body)["forecasts"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("no forecast rows")
    for row in rows:
        pd.Timestamp(row["period_end"])
        pd.Timedelta(row.get("period", "PT30M"))
        float(row["pv_estimate"])
    return rows


def cached(
    path: Path,
    now: datetime,
    fetch: Callable[[str, str], str],
    api_key: str,
    roofs: list[str],
    daily_calls: int = DEFAULT_DAILY_CALLS,
) -> dict | None:
    """The Solcast forecast in force for these rooftops, or None.

    A fetch asks every rooftop once (one call each) and is spaced so a day's
    fetches fit ``daily_calls``; calls are counted per UTC day, failed ones
    included, and a rate-limit reply spends the rest of the day. Offline or
    over budget, the stored forecast stays while under ``MAX_AGE``.
    """
    try:
        stored = data_store.read_json(path)
        if not isinstance(stored, dict):
            stored = {}
    except (OSError, ValueError):
        stored = {}
    today = now.date().isoformat()
    calls = int(stored.get("calls", 0)) if stored.get("calls_date") == today else 0
    same = stored.get("roofs") == roofs and isinstance(stored.get("forecasts"), dict)
    age = None
    if same and stored.get("fetched_utc"):
        age = now - datetime.fromisoformat(stored["fetched_utc"])

    def usable() -> dict | None:
        return stored if same and age is not None and timedelta(0) <= age < MAX_AGE else None

    if not roofs:
        return None
    spacing = timedelta(hours=24) / max(1, daily_calls // len(roofs))
    if same and age is not None and timedelta(0) <= age < spacing:
        return stored
    if calls + len(roofs) > daily_calls:
        return usable()
    forecasts, error = {}, None
    for roof in roofs:
        calls += 1
        try:
            forecasts[roof] = _rows(fetch(URL.format(roof=roof), api_key))
        except urllib.error.HTTPError as exc:
            error = f"HTTP {exc.code}"
            if exc.code in (402, 429):
                calls = max(calls, daily_calls)  # the plan's limit: wait for tomorrow
            break
        except (OSError, ValueError, KeyError, TypeError) as exc:
            error = f"{type(exc).__name__}: {exc}"
            break
    if error is None:
        stored = {"fetched_utc": now.isoformat(), "roofs": roofs, "forecasts": forecasts}
        same, age = True, timedelta(0)
    stored = {**stored, "calls_date": today, "calls": calls}
    if error is not None:
        stored["last_error"] = error
        stored["last_error_utc"] = now.isoformat()
    try:
        data_store.write_json(path, stored)
    except OSError:
        pass
    return usable()


def _roof_hourly(rows: list[dict], starts: pd.DatetimeIndex) -> pd.DataFrame:
    """Mean kW per hour start, only where the rows cover the whole hour."""
    ends = pd.DatetimeIndex([pd.Timestamp(r["period_end"]) for r in rows]).tz_convert("UTC")
    periods = pd.to_timedelta([r.get("period", "PT30M") for r in rows])
    frame = pd.DataFrame(
        {
            "hour": (ends - periods).floor("h"),
            "minutes": periods / pd.Timedelta(minutes=1),
            "p50": [float(r["pv_estimate"]) for r in rows],
            "p10": [float(r.get("pv_estimate10", r["pv_estimate"])) for r in rows],
            "p90": [float(r.get("pv_estimate90", r["pv_estimate"])) for r in rows],
        }
    )
    for q in ("p10", "p50", "p90"):
        frame[q] = frame[q] * frame["minutes"]  # energy-weighted mean below
    sums = frame.groupby("hour")[["minutes", "p10", "p50", "p90"]].sum()
    full = sums[sums["minutes"] >= 60]
    return (full[["p10", "p50", "p90"]].div(full["minutes"], axis=0)).reindex(starts)


def hourly(cache: dict | None, starts: pd.DatetimeIndex) -> dict | None:
    """P10/P50/P90 kW per hour start, summed over the rooftops (None where
    any rooftop misses the hour), and when Solcast issued it."""
    if not cache or not cache.get("forecasts"):
        return None
    starts = pd.DatetimeIndex(starts).tz_convert("UTC")
    total = None
    for rows in cache["forecasts"].values():
        roof = _roof_hourly(rows, starts)
        total = roof if total is None else total + roof  # NaN where either misses
    block = {
        q: [None if pd.isna(v) else round(float(v), 3) for v in total[q].to_numpy()]
        for q in ("p10", "p50", "p90")
    }
    block["fetched_utc"] = cache.get("fetched_utc")
    return block
