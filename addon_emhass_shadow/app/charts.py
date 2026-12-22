"""One day's solar forecast against what the panels gave, with the battery
plan — the data behind the panel's day chart, which steps from the oldest
logged forecast up to tomorrow.

Today and tomorrow, per local hour: the PV forecast the plan used for that
hour (the latest run issued before it started; for future hours the latest
run), the measured
hourly mean, whether a full battery throttled the panels (then the measured
value is not a forecast miss), and the battery SOC — measured up to now,
planned by the optimizer from the current hour on. The current hour shows
the live PV power and SOC.

The forecast of the day itself is one figure that later runs do not change
(day_forecast): the sun tile, this chart and the history table all show it.

A past day shows what was expected of it: the last solar forecast issued
before its sunrise, the consumption forecast made by its midnight and the plan
archived the evening before, against the measured values.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from functools import lru_cache
from zoneinfo import ZoneInfo

import data_store
import learning
import optimize
import pandas as pd
import pipeline

MAX_DAY = 1  # the forecast and the plan reach 48 h ahead: tomorrow at most
DAY_LABELS = {-1: ("Вчера", "Yesterday"), 0: ("Сегодня", "Today"), 1: ("Завтра", "Tomorrow")}


def _forecast(
    entries: list[dict], hour: pd.Timestamp, source: str = "pv", before: pd.Timestamp | None = None
) -> dict | None:
    """P10/P50/P90 of the latest run issued before ``hour`` that covers it.

    With ``before``, the latest run issued strictly before that instant
    instead (a past day's forecast from the evening before).
    """
    key = hour.isoformat()
    for entry in reversed(entries):  # the log is in issue order
        if source == "pv" and entry.get("pv_available") is False:
            continue
        issue = pd.Timestamp(entry["issue_utc"])
        if (issue > hour) if before is None else (issue >= before):
            continue
        starts = entry.get("starts_utc") or []
        if key not in starts:
            continue
        index = starts.index(key)
        values = {}
        raw = entry.get(source) or {}
        corrected_load = source == "load" and entry.get("load_p50_used") and raw.get("method") != "fallback"
        for q in ("p10", "p50", "p90"):
            series = entry.get(f"{source}_{q}_used")
            if corrected_load and not series:
                # Older logs retained the corrected median alone. Its raw
                # bounds cannot tell us whether the corrected band covered the load.
                values[q] = None
                continue
            series = series or raw.get(q) or []
            value = series[index] if index < len(series) else None
            if value is None:
                break  # a run without this source (Solcast is optional)
            values[q] = round(float(value), 3)
        else:
            return values
    return None


def _soc_plan(reports: list[dict]) -> dict[str, float]:
    """Planned SOC (%) per hour start: the mean of the hour's two ends.

    Every hour takes the newest plan issued at or before it, so past hours
    show what was actually planned for them and can be compared against the
    measured SOC. Reports older than any plan covering an hour leave None.
    """
    issued = []
    seen = set()
    for report in reports:
        optimizer = ((report or {}).get("advisory") or {}).get("optimizer") or {}
        soc = [float(v) for v in optimizer.get("soc_opt") or []]
        issue_text = (report or {}).get("issue_utc")
        if soc and issue_text and issue_text not in seen:
            seen.add(issue_text)
            issued.append((pd.Timestamp(issue_text), soc))
    issued.sort(key=lambda item: item[0])
    plan: dict[str, float] = {}
    for k, (issue, soc) in enumerate(issued):
        stop = issued[k + 1][0] if k + 1 < len(issued) else None
        for i, end in enumerate(soc):
            hour = issue + pd.Timedelta(hours=i)
            if stop is not None and hour >= stop:
                break
            start = soc[i - 1] if i else end
            plan[hour.isoformat()] = round((start + end) / 2 * 100, 1)
    return plan


def _hourly_plan(reports: list[dict], values_of) -> dict[str, float]:
    """Per-hour values of the newest plan issued at or before each hour.

    Same stitching as _soc_plan: past hours show what the run covering them
    planned, so the chart can compare plan against fact. ``values_of``
    extracts the per-hour list (one value per hour from the issue) from a
    report, or None when the report does not carry it.
    """
    issued = []
    seen = set()
    for report in reports:
        values = values_of(report or {})
        issue_text = (report or {}).get("issue_utc")
        if values and issue_text and issue_text not in seen:
            seen.add(issue_text)
            issued.append((pd.Timestamp(issue_text), values))
    issued.sort(key=lambda item: item[0])
    plan: dict[str, float] = {}
    for k, (issue, values) in enumerate(issued):
        stop = issued[k + 1][0] if k + 1 < len(issued) else None
        for i, value in enumerate(values):
            hour = issue + pd.Timedelta(hours=i)
            if stop is not None and hour >= stop:
                break
            plan[hour.isoformat()] = round(float(value), 3)
    return plan


def _floor_plan(reports: list[dict]) -> dict[str, float]:
    """Planned SOC floor (%) per hour from the reports' floor_profile."""

    def values(report: dict):
        profile = (report.get("advisory") or {}).get("floor_profile") or []
        floors = [step.get("floor_soc") for step in profile]
        if not floors or any(f is None for f in floors):
            return None
        return [float(f) * 100 for f in floors]

    return _hourly_plan(reports, values)


def _grid_plan(reports: list[dict]) -> dict[str, float]:
    """Planned grid import (kW) per hour from the optimizer's p_grid_kw."""

    def values(report):
        return ((report.get("advisory") or {}).get("optimizer") or {}).get("p_grid_kw")

    return _hourly_plan(reports, values)


def _live(opts: dict) -> tuple[float | None, float | None]:
    """PV power (kW) and SOC (%) right now; None when HA cannot say."""
    ent = pipeline.resolve_entities(opts)

    def read(entity: str | None, scale: float) -> float | None:
        entity = str(entity or "").strip()
        if not entity:
            return None
        try:
            return round(float(pipeline.ha_get(f"/api/states/{entity}", timeout=10, fresh=True)["state"]) * scale, 3)
        except Exception:
            return None

    parts = [read(e, sc) for e, sc in pipeline._role_pairs(ent, "pv_measured_kw")]
    return pipeline.sum_parts(parts), pipeline.site_soc(ent, lambda entity: read(entity, 1.0))


def _produced_this_hour(opts: dict, now: datetime) -> float | None:
    """PV energy (kWh) measured since the current hour began. Each reading is
    held until the next one, as HA records state changes; a stretch the
    sensor was unavailable counts as nothing produced, not as its last
    reading. A part given as a number in the settings is that constant.
    None when HA has no history for the hour."""
    ent = pipeline.resolve_entities(opts)
    pairs = [(str(e or "").strip(), sc) for e, sc in pipeline._role_pairs(ent, "pv_measured_kw")]
    pairs = [(e, sc) for e, sc in pairs if e]
    hour = pd.Timestamp(now).floor("h").to_pydatetime()
    sensors = [e for e, _ in pairs if pipeline._plain_number(e) is None]
    try:
        history = pipeline.fetch_history(hour, now, sensors) if sensors else {}
    except Exception:
        return None
    elapsed_h = (now - hour).total_seconds() / 3600.0
    parts = []
    for entity, scale in pairs:
        manual = pipeline._plain_number(entity)
        if manual is not None:
            parts.append(manual * scale * elapsed_h)
            continue
        samples = pipeline.gauge_samples(history.get(entity, []), scale)
        if not any(value is not None for _, value in samples):
            parts.append(None)
            continue
        kwh = 0.0
        for (at, value), (until, _) in zip(samples, [*samples[1:], (now, None)], strict=True):
            seconds = (min(until, now) - max(at, hour)).total_seconds()
            if value is not None:
                kwh += value * max(seconds, 0.0) / 3600.0
        parts.append(kwh)
    return pipeline.sum_parts(parts)


def day_hours(start: pd.Timestamp) -> pd.DatetimeIndex:
    """The whole UTC hours that start within the local day beginning at
    ``start``: forecasts and measurements are kept on that grid, so in a
    half-hour zone (UTC+5:30) the day's first hour starts at 00:30 local."""
    end = start + pd.DateOffset(days=1)
    return pd.date_range(
        start.tz_convert(UTC).ceil("h"), end.tz_convert(UTC), freq="h", inclusive="left"
    )


def day_cutoff(start: pd.Timestamp) -> pd.Timestamp:
    """A run issued before this instant saw the whole local day ahead.

    Runs log the hour they were made in, so a run at 00:xx carries the start of
    the day's first hour, and the next hour's run is the first late one.
    """
    return day_hours(start)[0] + pd.Timedelta(hours=1)


@lru_cache(maxsize=4096)
def _sun_events(start: pd.Timestamp, latitude: float, longitude: float) -> tuple[pd.Timestamp, pd.Timestamp]:
    import pvlib

    events = pvlib.solarposition.sun_rise_set_transit_spa(pd.DatetimeIndex([start]), latitude, longitude)
    return events["sunrise"].iloc[0], events["sunset"].iloc[0]


def sun_cutoff(start: pd.Timestamp, opts: dict) -> pd.Timestamp:
    """The solar forecast of a day is the last run issued before this instant:
    the hour the sun rises in, so that nothing had been produced yet.

    Midnight's cutoff (``day_cutoff``) without a location or a sunrise.
    """
    midnight = day_cutoff(start)
    latitude, longitude = opts.get("latitude"), opts.get("longitude")
    if latitude is None or longitude is None:
        return midnight
    sunrise, _ = _sun_events(start, float(latitude), float(longitude))
    return midnight if pd.isna(sunrise) else sunrise.tz_convert(UTC).floor("h")


def daylight_hours(start: pd.Timestamp, opts: dict, audit: pd.DataFrame) -> pd.DatetimeIndex:
    """Hours that can contribute to daily PV, including partial sunrise and sunset hours."""
    hours = day_hours(start)
    latitude, longitude = opts.get("latitude"), opts.get("longitude")
    if latitude is None or longitude is None:
        if "solar_elevation_deg" not in audit:
            return hours
        elevation = pd.to_numeric(audit["solar_elevation_deg"].reindex(hours), errors="coerce")
        return hours[elevation.isna() | (elevation > 0)]
    sunrise, sunset = _sun_events(start, float(latitude), float(longitude))
    if pd.notna(sunrise) and pd.notna(sunset) and sunrise < sunset:
        return hours[(hours + pd.Timedelta(hours=1) > sunrise) & (hours < sunset)]
    # Polar days and nights may have neither crossing.
    import pvlib

    sun = pvlib.solarposition.get_solarposition(hours + pd.Timedelta(minutes=30), float(latitude), float(longitude))
    return hours[sun["apparent_elevation"].to_numpy() > 0]


def pv_incomplete(measured: pd.Series, daylight: pd.DatetimeIndex) -> bool:
    values = pd.to_numeric(measured.reindex(daylight), errors="coerce")
    return bool(values.isna().any() or (values < 0).any())


def day_forecast(
    entries: list[dict], start: pd.Timestamp, measured: pd.Series, cutoff: pd.Timestamp | None = None
) -> dict | None:
    """What the app forecast for the local day beginning at ``start``: the one
    figure the sun tile, the day chart and the history table show.

    It is the last run issued before ``cutoff`` (``sun_cutoff``; midnight's by
    default), so it stays the same from sunrise on. Without such a run (a
    fresh install, the add-on was off) it is the day's first run: what
    ``measured`` (PV, kW per hour start) shows before it plus its forecast for
    the rest, with ``from`` naming its local time. ``issued`` is when the run before the cutoff was
    made: its local time, with the date when it is older than the evening before.
    ``hours`` holds the P10/P50/P90 by hour start. None when an hour of the
    day has neither.
    """
    hours = day_hours(start)
    cutoff = cutoff or day_cutoff(start)
    end = (start + pd.DateOffset(days=1)).tz_convert(UTC)
    issued = [(pd.Timestamp(e["issue_utc"]), e) for e in entries if e.get("pv_available") is not False]
    early = [e for issue, e in issued if issue < cutoff]
    found = {h: _forecast(early, h, before=cutoff) for h in hours}
    if early:
        # A first run in the night does not cover the dark hours before it.
        dark = {"p10": 0.0, "p50": 0.0, "p90": 0.0}
        found = {h: dark if f is None and h < cutoff else f for h, f in found.items()}
    first, done = None, 0.0
    if None in found.values():
        first, run = next(((i, e) for i, e in issued if cutoff <= i < end), (None, None))
        if first is None:
            return None
        past = pd.to_numeric(measured.reindex(hours[hours < first]), errors="coerce")
        found = {h: _forecast([run], h) for h in hours[hours >= first]}
        if past.isna().any() or None in found.values():
            return None
        done = float(past.sum())
    issued_at = None
    if first is None:
        made = max(issue for issue, _ in issued if issue < cutoff).tz_convert(start.tz)
        evening_before = made >= start - pd.DateOffset(days=1, hours=-12)
        issued_at = made.strftime("%H:%M" if evening_before else "%d.%m %H:%M")
    return {
        "kwh": round(done + sum(f["p50"] for f in found.values()), 1),
        "from": None if first is None else first.tz_convert(start.tz).strftime("%H:%M"),
        "issued": issued_at,
        "hours": found,
    }


def _min_day(entries: list[dict], today: pd.Timestamp, tz: ZoneInfo, opts: dict) -> int:
    """Offset of the first day whose own forecast (``day_forecast``) is logged."""
    if not entries:
        return 0
    first = pd.Timestamp(entries[0]["issue_utc"]).tz_convert(tz)
    late = first >= sun_cutoff(first.normalize(), opts)
    return min(0, (first.date() - today.date()).days + late)


def _with_recent_hours(audit, current, opts):
    """Fill the display gap since the last run without touching the planner's audit."""
    if audit.empty:
        return audit
    start = max(audit.index.max() + pd.Timedelta(hours=1), current - pd.Timedelta(hours=24))
    if start >= current:
        return audit
    hours = pd.date_range(start, current, freq="h", inclusive="left").to_pydatetime().tolist()
    try:
        rows = pipeline._rows_for_hours(opts, pipeline.resolve_entities(opts), hours)
    except (OSError, KeyError, TypeError, ValueError):
        return audit  # Recorder may be offline. Never substitute a forecast for a measurement.
    if not rows:
        return audit
    recent = pd.DataFrame(rows)
    recent["start_utc"] = pd.to_datetime(recent["start_utc"], utc=True)
    return pd.concat([audit, recent.set_index("start_utc")])


def _outage_seconds(stamps, now, entity):
    """Down intervals in seconds within each hour. Recorder also covers the live hour."""
    if not len(stamps) or stamps[0] >= now:
        return {}
    transitions = []
    if entity:
        try:
            states = pipeline.fetch_history(stamps[0].to_pydatetime(), now, [entity])
            transitions = pipeline.grid_status_series(states.get(entity, []))
        except (OSError, ValueError, KeyError):
            pass  # The measured event log remains available offline.
    spans = {}
    if transitions:
        intervals = [
            (at, transitions[i + 1][0] if i + 1 < len(transitions) else now)
            for i, (at, state) in enumerate(transitions)
            if state == "down"
        ]
        spans = {s: [] for s in stamps if transitions[0][0] <= s < now}
    else:
        try:
            events = pipeline.load_outage_events()
        except (OSError, ValueError, KeyError, sqlite3.Error):
            return {}  # Keep the hourly audit when both detailed sources are unavailable.
        intervals = [
            (e.start, e.end) for e in events
            if e.source == "measured" and e.end and e.end > stamps[0] and e.start < now
        ]
    for begin, end in sorted(intervals):
        for stamp in stamps:
            left = max(0, (begin - stamp).total_seconds())
            right = min(3600, (min(now, end) - stamp).total_seconds())
            if left >= right:
                continue
            parts = spans.setdefault(stamp, [])
            if parts and left <= parts[-1][1]:
                parts[-1][1] = max(parts[-1][1], right)
            else:
                parts.append([left, right])
    return spans


def throttled_hours(audit: pd.DataFrame) -> pd.Series:
    """Hours when the panels could have given more than the inverter took."""
    if "pv_filter" not in audit:
        return pd.Series(dtype=bool)
    elevation = pd.to_numeric(audit.get("solar_elevation_deg", pd.Series(index=audit.index, dtype=float)), errors="coerce")
    daylight = audit["pv_filter"].ne("outside_daylight") & (elevation.isna() | (elevation > 10))
    # The recorded flag knows the charge limit even when grid quality
    # determined pv_filter. Only older rows need the power-based estimate.
    flag = audit.get("possible_pv_curtailment", pd.Series(index=audit.index, dtype="boolean"))
    limited = audit["pv_filter"].eq("possible_curtailment") | flag.eq(True).fillna(False)
    legacy = daylight & elevation.notna() & flag.isna() & ~limited
    if legacy.any():
        limited.loc[legacy] = pipeline.pv_sink_limited_mask(audit.loc[legacy])
    return daylight & limited


def day_charts(
    report: dict | None, now: datetime | None = None, live: bool = True, day: int = 0
) -> dict:
    """One local day: ``day`` 0 is today, 1 tomorrow, -1 yesterday; clamped
    to the days the forecast log can show."""
    opts = pipeline.options()
    tz = ZoneInfo(opts.get("time_zone", "UTC"))
    now = now or datetime.now(UTC)
    current = pd.Timestamp(now).floor("h")
    try:
        history = learning.ForecastHistory(pipeline.DATA)
        earliest = history.earliest()
    except OSError:
        history, earliest = None, []
    try:
        audit = pipeline._read_audit()
    except (OSError, ValueError):
        audit = pd.DataFrame()
    if live and day in (0, -1):
        audit = _with_recent_hours(audit, current, opts)
    audit = audit[~audit.index.duplicated(keep="last")]
    throttled = throttled_hours(audit)
    today = pd.Timestamp(now).tz_convert(tz).normalize()
    min_day = _min_day(earliest, today, tz, opts)
    day = max(min_day, min(MAX_DAY, int(day)))
    start = today + pd.DateOffset(days=day)
    try:
        entries = history.for_day(start) if history else []
    except OSError:
        entries = history.recent
    past_day = day < 0
    try:
        archived = data_store.json_paths(pipeline.DATA / "shadow_reports")
    except OSError:
        archived = []
    if past_day:
        # The plan archived the evening before: the last run of that day.
        evening = f"{start - pd.DateOffset(days=1):%Y-%m-%d}"
        reports, archived = [], [p for p in archived if p.stem == evening]
    else:
        # The latest plan covers only the hours since its issue; earlier hours
        # of the day get their plan from the archived reports of previous runs.
        reports, archived = ([report] if report else []), archived[-3:]
    for path in archived:
        try:
            reports.append(data_store.read_json(path))
        except (OSError, json.JSONDecodeError):
            continue
    cutoff = sun_cutoff(start, opts)
    before = cutoff if past_day else None
    plan = _soc_plan(reports)
    floor_plan = _floor_plan(reports)
    grid_plan = _grid_plan(reports)
    cheap_windows = optimize._cheap_windows(opts) if opts.get("tariff_enabled", False) else []
    live_pv, live_soc = _live(opts) if live and day == 0 else (None, None)
    produced = _produced_this_hour(opts, now) if live and day == 0 else None

    weather = pipeline.archived_weather() if not past_day else None

    def number(row, column) -> float | None:
        if row is None or column not in row or pd.isna(row[column]):
            return None
        return float(row[column])

    measured = audit["pv_measured_kw"] if "pv_measured_kw" in audit else pd.Series(dtype=float)
    fixed = day_forecast(entries, start, measured, cutoff)
    label, label_en = DAY_LABELS.get(day, ("", ""))
    hours = []
    done = []  # kWh by hour up to now, unrounded: the history table sums the same
    stamps = day_hours(start)
    spans = _outage_seconds(stamps, now, opts.get("entity_grid_status") if live and day == 0 else None)
    for stamp in stamps:
        key = stamp.isoformat()
        row = audit.loc[stamp] if stamp in audit.index else None
        actual = number(row, "pv_measured_kw")
        soc = number(row, "soc_mean")
        grid_actual = number(row, "grid_power_kw_raw_sign")
        outage = row is not None and (
            row.get("raw_grid_status") == "outage"
            or row.get("grid_quality") in ("recorded_outage", "low_grid_voltage")
        )
        wall = stamp.tz_convert(tz)
        cheap = bool(cheap_windows) and optimize._is_cheap_minute(
            wall.hour * 60 + wall.minute, cheap_windows
        )
        is_current = stamp == current
        if is_current:
            # The bar is the hour's energy, like the forecast it stands next
            # to: what has been produced so far, not the power at this moment.
            actual = produced if produced is not None else actual
            soc = live_soc / 100.0 if live_soc is not None else soc
        if stamp <= current and actual is not None:
            done.append(actual)
        hours.append(
            {
                "start_utc": key,
                "label": stamp.tz_convert(tz).strftime("%H"),
                # The run the plan uses now, and the day's own forecast.
                "forecast": _forecast(entries, stamp, before=before),
                "weather": pipeline.weather_hour(weather, stamp) if stamp >= current else None,
                "day_forecast": fixed["hours"].get(stamp) if fixed else None,
                "actual_kw": None if actual is None else round(actual, 3),
                "live_kw": live_pv if is_current else None,
                "load_actual_kw": number(row, "load_kw"),
                "load_forecast_kw": (
                    _forecast(entries, stamp, "load", day_cutoff(start) if past_day else None) or {}
                ).get("p50"),
                "solcast_kw": (_forecast(entries, stamp, "solcast", before) or {}).get("p50"),
                "throttled": bool(stamp in throttled.index and throttled.loc[stamp]),
                "soc_pct": None if soc is None else round(soc * 100, 1),
                "soc_plan_pct": plan.get(key),
                "floor_plan_pct": floor_plan.get(key),
                "grid_actual_kw": None if grid_actual is None else round(grid_actual, 3),
                "grid_plan_kw": grid_plan.get(key),
                "cheap": cheap,
                "outage": bool(spans.get(stamp, outage)),
                "outage_seconds": spans.get(stamp),
                # The audit has this hour: "outage" False then means the grid was up.
                "observed": row is not None,
                "past": stamp < current,
                "current": is_current,
            }
        )
    days = [
        {
            "label": label,
            "label_en": label_en,
            "date": start.strftime("%d.%m"),
            "date_iso": start.strftime("%Y-%m-%d"),
            "hours": hours,
            "forecast_kwh": fixed["kwh"] if fixed else None,
            "forecast_from": fixed["from"] if fixed else None,
            "forecast_issued": fixed["issued"] if fixed else None,
            "pv_partial": past_day and pv_incomplete(measured, daylight_hours(start, opts, audit)),
            "actual_kwh": round(sum(done), 2) if done else None,
        }
    ]
    if plan:
        note = note_en = None
    elif past_day:
        note = "нет плана предыдущего вечера — линии плана пустые"
        note_en = "no plan from the evening before — plan lines are empty"
    else:
        note = "нет плана оптимизатора — линия SOC только по факту"
        note_en = "no optimizer plan — the SOC line is actuals only"
    return {
        "now_utc": now.isoformat(),
        "now_fraction": round(now.minute / 60, 3),
        "plan_note": note,
        "plan_note_en": note_en,
        "day": day,
        "min_day": min_day,
        "max_day": MAX_DAY,
        "days": days,
    }
