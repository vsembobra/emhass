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

A past day shows what was expected of it the evening before: the last
forecast issued before its midnight and the plan archived that evening,
against the measured values.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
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
        issue = pd.Timestamp(entry["issue_utc"])
        if (issue > hour) if before is None else (issue >= before):
            continue
        starts = entry.get("starts_utc") or []
        if key not in starts:
            continue
        index = starts.index(key)
        values = {}
        for q in ("p10", "p50", "p90"):
            series = entry.get(f"{source}_{q}_used") or (entry.get(source) or {}).get(q) or []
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
            return round(float(pipeline.ha_get(f"/api/states/{entity}", timeout=10)["state"]) * scale, 3)
        except Exception:
            return None

    parts = [read(e, sc) for e, sc in pipeline._role_pairs(ent, "pv_measured_kw")]
    return pipeline.sum_parts(parts), read(ent["soc"], 1.0)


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


def _min_day(entries: list[dict], today: pd.Timestamp, tz: ZoneInfo) -> int:
    """Offset of the first day with a forecast issued the evening before."""
    if not entries:
        return 0
    first = pd.Timestamp(entries[0]["issue_utc"]).tz_convert(tz).date()
    return min(0, (first - today.date()).days + 1)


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
        entries = learning.read_forecast_log(pipeline.DATA / "forecast_log.jsonl")
    except OSError:
        entries = []
    try:
        audit = pipeline._read_audit()
    except (OSError, ValueError):
        audit = pd.DataFrame()
    throttled = (
        (audit["pv_filter"] == "possible_curtailment") | pipeline.pv_sink_limited_mask(audit)
        if "pv_filter" in audit
        else pd.Series(dtype=bool)
    )
    today = pd.Timestamp(now).tz_convert(tz).normalize()
    min_day = _min_day(entries, today, tz)
    day = max(min_day, min(MAX_DAY, int(day)))
    start = today + pd.DateOffset(days=day)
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
    before = start.tz_convert(UTC) if past_day else None
    plan = _soc_plan(reports)
    floor_plan = _floor_plan(reports)
    grid_plan = _grid_plan(reports)
    cheap_windows = optimize._cheap_windows(opts) if opts.get("tariff_enabled", False) else []
    live_pv, live_soc = _live(opts) if live and day == 0 else (None, None)
    produced = _produced_this_hour(opts, now) if live and day == 0 else None

    def number(row, column) -> float | None:
        if row is None or column not in row or pd.isna(row[column]):
            return None
        return float(row[column])

    label, label_en = DAY_LABELS.get(day, ("", ""))
    hours = []
    for stamp in day_hours(start):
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
        hours.append(
            {
                "start_utc": key,
                "label": stamp.tz_convert(tz).strftime("%H"),
                "forecast": _forecast(entries, stamp, before=before),
                "actual_kw": None if actual is None else round(actual, 3),
                "live_kw": live_pv if is_current else None,
                "load_actual_kw": number(row, "load_kw"),
                "load_forecast_kw": (_forecast(entries, stamp, "load", before) or {}).get("p50"),
                "solcast_kw": (_forecast(entries, stamp, "solcast", before) or {}).get("p50"),
                "throttled": bool(stamp in throttled.index and throttled.loc[stamp]),
                "soc_pct": None if soc is None else round(soc * 100, 1),
                "soc_plan_pct": plan.get(key),
                "floor_plan_pct": floor_plan.get(key),
                "grid_actual_kw": None if grid_actual is None else round(grid_actual, 3),
                "grid_plan_kw": grid_plan.get(key),
                "cheap": cheap,
                "outage": bool(outage),
                # The audit has this hour: "outage" False then means the grid was up.
                "observed": row is not None,
                "past": stamp < current,
                "current": is_current,
            }
        )
    p50 = [h["forecast"]["p50"] for h in hours if h["forecast"]]
    # The current hour's production so far counts too: "ahead" holds only the
    # rest of that hour, so leaving it out lost part of the hour from both.
    done = [
        h["actual_kw"] for h in hours if (h["past"] or h["current"]) and h["actual_kw"] is not None
    ]
    ahead = sum(
        h["forecast"]["p50"] * (1 - now.minute / 60 if h["current"] else 1.0)
        for h in hours
        if h["forecast"] and not h["past"]
    )
    days = [
        {
            "label": label,
            "label_en": label_en,
            "date": start.strftime("%d.%m"),
            "date_iso": start.strftime("%Y-%m-%d"),
            "hours": hours,
            "forecast_kwh": round(sum(p50), 1) if p50 else None,
            "actual_kwh": round(sum(done), 1) if done else None,
            "ahead_kwh": round(ahead, 1),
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
