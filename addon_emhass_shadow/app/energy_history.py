"""Measured energy for the history tab. Calendar dates are local, intervals UTC."""

import hashlib
import json
import math
from datetime import UTC, date, datetime, time, timedelta
from itertools import groupby
from zoneinfo import ZoneInfo

import data_store
import pipeline
import power_flow

DAY = timedelta(days=1)
HOUR = timedelta(hours=1)


def _bounds(period, anchor, end, today):
    first = date.fromisoformat(anchor) if anchor else today
    if first > today:
        raise ValueError("future date")
    if period == "week":
        first -= timedelta(days=first.weekday())
        last = first + 6 * DAY
    elif period == "month":
        first = first.replace(day=1)
        last = (first + 31 * DAY).replace(day=1) - DAY
    elif period == "day":
        last = first
    elif period == "custom" and anchor:
        last = date.fromisoformat(end)
    else:
        raise ValueError("invalid period")
    if last < first or (period == "custom" and last > today):
        raise ValueError("invalid dates")
    previous = (first - DAY).replace(day=1) if period == "month" else first - (last - first + DAY)
    return previous, first, min(today, last), last + DAY


def _archive(start, stop):
    if not data_store.exists(pipeline.DATA / "hourly_audit.jsonl"):
        return {}
    audit = pipeline._read_audit()
    selected = audit[(audit.index >= start) & (audit.index < stop)]
    return {at: row.dropna().to_dict() for at, row in selected.iterrows()}


def _intervals(first, last, tz, stop):
    for i in range((last - first).days + 1):
        day = first + i * DAY
        cursor = datetime.combine(day, time.min, tz).astimezone(UTC)
        end = min(stop, datetime.combine(day + DAY, time.min, tz).astimezone(UTC))
        while cursor < end:
            until = min(cursor + HOUR, end)
            yield cursor, until
            cursor = until


def _read(ports, spans, archive, tz, now):
    """Prefer the original recorded integrals. Ask Recorder for legacy and live gaps."""
    values = {}
    missing = []
    # Restored Recorder data should outlive its purge, just like the audit.
    # Cache only complete past local days, scoped to the actual set of meters.
    scope = hashlib.sha256(json.dumps([str(tz), ports], sort_keys=True).encode()).hexdigest()[:20]
    cache = pipeline.DATA / "energy_history" / scope
    restored = {}
    for day, group in groupby(spans, key=lambda span: span[0].astimezone(tz).date()):
        intervals = list(group)
        absent = []
        for start, end in intervals:
            stored = archive.get(start, {})
            if end - start == HOUR and "flow_grid_s" in stored:
                values[start] = {k[5:]: v for k, v in stored.items() if k.startswith("flow_")}
            else:
                absent.append((start, end))
        if not absent:
            continue
        path = cache / (day.isoformat() + ".json")
        if data_store.exists(path):
            saved = data_store.read_json(path)
            for start, end in absent:
                if end - start == HOUR and start.isoformat() in saved:
                    values[start] = saved[start.isoformat()]
                else:
                    missing.append((start, end))
            continue
        midnight = datetime.combine(day + DAY, time.min, tz).astimezone(UTC)
        if intervals[-1][1] == midnight and midnight <= now - HOUR:
            restored[path] = [start for start, _ in intervals]
        missing.extend(absent)

    entities = sorted(
        {
            e
            for pairs in ports.values()
            for e, _ in pairs
            if e and e.lower() != "none" and pipeline._plain_number(e) is None
        }
    )
    failed = False
    while missing:
        # Read newest first, in the same bounded chunks as the scheduler.
        stop = missing[-1][1]
        chunk = []
        while missing and stop - missing[-1][0] <= pipeline.BACKFILL_CHUNK_DAYS * DAY:
            chunk.append(missing.pop())
        try:
            history = pipeline.fetch_history(chunk[-1][0], stop, entities) if not failed else {}
        except (OSError, ValueError, TimeoutError):
            history = {}
            failed = True
        for (start, end), row in zip(
            chunk, power_flow.intervals(ports, history, chunk), strict=True
        ):
            # Old hourly means can estimate *unsigned* channels only. A signed
            # mean cannot tell us how much energy travelled in either direction.
            if end - start == HOUR and start in archive:
                for port in ("home", "solar"):
                    mean = archive[start].get(power_flow.FIELDS[port])
                    if (
                        not row[port + "_s"]
                        and mean is not None
                        and math.isfinite(mean)
                        and mean >= 0
                    ):
                        row[port] = mean
                        row[port + "_s"] = 3600
                        row.setdefault("estimated", []).append(port)
            values[start] = row
    for path, starts in restored.items():
        if all(
            values[start].get(port + "_s") == 3600 and not values[start].get("estimated")
            for start in starts
            for port in ports
        ):
            data_store.write_json(path, {start.isoformat(): values[start] for start in starts})

    rows = []
    for start, end in spans:
        row = values[start]
        for port, directions in power_flow.DIRECTIONS.items():
            row.setdefault(port + "_s", 0)
            for key in directions:
                row.setdefault(key, None)
        row["seconds"] = (end - start).total_seconds()
        rows.append(row)
    return rows, failed


def _sum(rows):
    result = {
        "seconds": sum(r["seconds"] for r in rows),
        "estimated": sorted({k for r in rows for k in r.get("estimated", [])}),
    }
    for port, directions in power_flow.DIRECTIONS.items():
        key = port + "_s"
        result[key] = sum(r.get(key, 0) for r in rows)
        for name in directions:
            parts = [r[name] for r in rows if r.get(name) is not None]
            result[name] = math.fsum(parts) if parts else None
    return result


def report(opts, period, anchor, end, now=None):
    tz = ZoneInfo(opts["time_zone"])
    now = (now or datetime.now(UTC)).astimezone(UTC)
    today = now.astimezone(tz).date()
    previous, first, last, following = _bounds(period, anchor, end, today)
    start = datetime.combine(first, time.min, tz).astimezone(UTC)
    stop = min(now, datetime.combine(last + DAY, time.min, tz).astimezone(UTC))
    prior = datetime.combine(previous, time.min, tz).astimezone(UTC)
    prior_stop = min(start, prior + (stop - start)) if last == today else start
    spans = list(_intervals(first, last, tz, stop))
    comparison = list(_intervals(previous, first - DAY, tz, prior_stop))
    archive = _archive(prior, stop)
    ports = power_flow.power_ports(pipeline.resolve_entities(opts))
    hours, failed = _read(ports, spans, archive, tz, now)
    before, prior_failed = _read(ports, comparison, archive, tz, now)
    totals = _sum(hours)
    peak = None
    days = {}
    for (at, _), row in zip(spans, hours, strict=True):
        row["start"] = at.astimezone(tz).isoformat()
        days.setdefault(row["start"][:10], []).append(row)
        if row.get("home_s") == 3600 and (not peak or row["home"] > peak["kw"]):
            peak = {"kw": row["home"], "start": row["start"]}
    rows = hours if first == last else [dict(_sum(group), start=day) for day, group in days.items()]
    return {
        "today": today.isoformat(),
        "first": first.isoformat(),
        "last": last.isoformat(),
        "back": previous.isoformat(),
        "next": following.isoformat() if following <= today else None,
        "until": stop.astimezone(tz).isoformat(),
        "zone": str(tz),
        "prior_until": prior_stop.astimezone(tz).isoformat(),
        "comparable": last != today or prior_stop - prior == stop - start,
        "totals": totals,
        "previous": _sum(before),
        "rows": rows,
        "peak": peak,
        "average": totals["home"] * 3600 / totals["home_s"] if totals["home_s"] else None,
        "recorder_error": failed or prior_failed,
    }
