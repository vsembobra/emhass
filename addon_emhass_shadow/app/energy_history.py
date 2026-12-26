"""Measured energy for the history tab. Calendar dates are local, intervals UTC."""

import asyncio
import hashlib
import json
import math
import threading
from datetime import UTC, date, datetime, time, timedelta
from functools import cache
from itertools import groupby
from zoneinfo import ZoneInfo

import aiohttp
import data_store
import pipeline
import power_flow

DAY = timedelta(days=1)
HOUR = timedelta(hours=1)
STEP = timedelta(minutes=5)
_CACHE_LOCK = threading.Lock()
_UNSIGNED = ("home", "solar")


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


def _means(ports, start, stop, period):
    """Only non-directional sensors. HA converts mean and minimum to W."""
    ids = sorted({e for key in _UNSIGNED for e, _ in ports.get(key, []) if e.startswith("sensor.")})
    if not ids:
        return {}
    try:
        stats = asyncio.run(
            pipeline._ws_request(
                {
                    "type": "recorder/statistics_during_period",
                    "start_time": start.isoformat(),
                    "end_time": stop.isoformat(),
                    "statistic_ids": ids,
                    "period": period,
                    "types": ["mean", "min"],
                    "units": {"power": "W"},
                },
                timeout=8,
            )
        )
        by_id = {
            entity: {
                pipeline._stat_hour(r["start"]): r["mean"] / 1000
                for r in rows
                if r.get("mean") is not None
                and math.isfinite(r["mean"])
                and r["mean"] >= 0
                and r.get("min", 0) >= 0
            }
            for entity, rows in (stats or {}).items()
            if entity in ids
        }
    except (aiohttp.ClientError, OSError, RuntimeError, KeyError, TypeError, ValueError):
        return {}
    result = {}
    for key in _UNSIGNED:
        parts = [by_id.get(e, {}) for e, _ in ports.get(key, [])]
        if parts and all(parts):
            result[key] = {
                at: sum(p[at] for p in parts) for at in set.intersection(*map(set, parts))
            }
    return result


def _measure(ports, chunk, tz):
    """Split raw signed readings before summing, even within five minutes."""
    start, stop = chunk[0][0], chunk[-1][1]
    bins = [
        (at + i * STEP, min(at + (i + 1) * STEP, end))
        for at, end in chunk
        for i in range(math.ceil((end - at) / STEP))
    ]
    means = {}
    # Never extrapolate a missing five-minute mean to a full interval.
    if stop - start >= HOUR and start.minute % 5 == 0 and all(b - a == STEP for a, b in bins):
        stats = _means(ports, start, stop, "5minute")
        means = {k: series for k, series in stats.items() if all(a in series for a, _ in bins)}
    raw = {k: pairs for k, pairs in ports.items() if k not in means}
    ids = sorted(
        {
            e
            for pairs in raw.values()
            for e, _ in pairs
            if e and e.lower() != "none" and pipeline._plain_number(e) is None
        }
    )
    history = pipeline.fetch_history(start, stop, ids) if ids else {}
    readings = power_flow.intervals(raw, history, bins)
    values = {}
    for at, end in chunk:
        detail = []
        left = at
        while left < end:
            row = next(readings)
            seconds = min(STEP, end - left).total_seconds()
            for key, series in means.items():
                row[key] = series[left] * (STEP / HOUR)
                row[key + "_s"] = seconds
            row.update(seconds=seconds, start=left.astimezone(tz).isoformat())
            detail.append(row)
            left += STEP
        values[at] = dict(_sum(detail), bins=detail)
    return values


def _matches(original, measured):
    """Keep audit totals authoritative when attaching finer detail."""
    return all(
        original.get(key) is not None
        and measured.get(key) is not None
        and math.isclose(original[key], measured[key], abs_tol=1e-7)
        for names in power_flow.DIRECTIONS.values()
        for key in names
    ) and all(abs(original.get(k + "_s", 0) - 3600) < 1e-6 for k in power_flow.DIRECTIONS)


def _read(ports, spans, archive, tz, now, detail=False):
    """Cache complete hours by meter set. Never bridge gaps with a net mean."""
    scope = hashlib.sha256(json.dumps([str(tz), ports], sort_keys=True).encode()).hexdigest()[:20]
    cache = pipeline.DATA / "energy_history" / scope
    values, missing, updates = {}, [], {}
    for day, group in groupby(spans, key=lambda span: span[0].astimezone(tz).date()):
        path = cache / (day.isoformat() + ".json")
        saved = data_store.read_json(path) if data_store.exists(path) else {}
        for at, end in group:
            if end - at == HOUR:
                stored = archive.get(at, {})
                cached = saved.get(at.isoformat())
                if "flow_grid_s" in stored:
                    values[at] = {k[5:]: v for k, v in stored.items() if k.startswith("flow_")}
                    if detail and cached and cached.get("bins") and _matches(values[at], cached):
                        values[at]["bins"] = cached["bins"]
                elif cached:
                    values[at] = cached
                if at in values and (not detail or "bins" in values[at]):
                    continue
            missing.append((at, end))

    failed = False
    while missing:
        # A cached hour splits the request. Never read through days of cached history.
        stop = missing[-1][1]
        chunk = [missing.pop()]
        while (
            missing
            and missing[-1][1] == chunk[-1][0]
            and stop - missing[-1][0] <= pipeline.BACKFILL_CHUNK_DAYS * DAY
            and chunk[0][1] - chunk[0][0] == HOUR
        ):
            chunk.append(missing.pop())
        chunk.reverse()
        try:
            measured = _measure(ports, chunk, tz) if not failed else {}
        except (OSError, ValueError):
            measured = {}
            failed = True
        hourly = None
        for at, end in chunk:
            row = measured.get(at, {})
            full = end - at == HOUR
            complete = full and all(abs(row.get(k + "_s", 0) - 3600) < 1e-6 for k in ports)
            if at in values:
                # Preserve the original audit. Only attach detail that reconciles.
                if complete and _matches(values[at], row):
                    values[at]["bins"] = row["bins"]
                else:
                    continue
            else:
                values[at] = row
            if complete and end <= now - STEP:
                path = cache / (at.astimezone(tz).date().isoformat() + ".json")
                updates.setdefault(path, {})[at.isoformat()] = row
            if not full or complete:
                continue
            for key in _UNSIGNED:
                if row.get(key + "_s"):
                    continue
                mean = archive.get(at, {}).get(power_flow.FIELDS[key])
                if mean is None and at.minute == 0:
                    if hourly is None:
                        hourly = _means(ports, chunk[0][0], stop, "hour")
                    mean = hourly.get(key, {}).get(at)
                if mean is not None and math.isfinite(mean) and mean >= 0:
                    row[key] = mean
                    row[key + "_s"] = 3600
                    row.setdefault("estimated", []).append(key)
                    row.pop("bins", None)
    for path, added in updates.items():
        with _CACHE_LOCK:
            saved = data_store.read_json(path) if data_store.exists(path) else {}
            data_store.write_json(path, saved | added)

    rows = []
    for start, end in spans:
        row = values[start]
        for port, directions in power_flow.DIRECTIONS.items():
            key = port + "_s"
            row.setdefault(key, 0)
            if abs(row[key] - 3600) < 1e-6:
                row[key] = 3600
            for name in directions:
                row.setdefault(name, None)
        row["seconds"] = (end - start).total_seconds()
        if not detail:
            row.pop("bins", None)
        rows.append(row)
    return rows, failed


def backup_split(archive, totals, starts):
    """Scale a measured whole-hour split to the authoritative household total."""
    if not starts or totals.get("home") is None or totals["home_s"] < totals["seconds"] - .001:
        return None
    load = backup = 0.
    for start in starts:
        row = archive.get(start, {})
        total, ups = row.get("load_kw"), row.get("critical_load_kw")
        if (total is None or ups is None or not 0 <= ups <= total + .05 or total < 0
                or row.get("backup_uncertain") or row.get("load_filter") == "inverter_set"):
            return None
        load += total
        backup += min(total, ups)
    if not load and totals["home"]:
        return None
    share = totals["home"] * (backup / load) if load else 0.
    return {"backup": share, "non_backup": totals["home"] - share, "hours": len(starts)}


def _meter_samples(rows):
    """HA change accounts for resets, including local midnight and DST."""
    samples = {}
    for row in rows:
        try:
            at = pipeline._stat_hour(row["start"])
            if "end" in row and pipeline._stat_hour(row["end"]) != at + HOUR:
                continue
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            continue
        change = pipeline._finite(row.get("change"))
        samples[at] = (
            round(change, 9) if change is not None and change >= 0 else None,
            pipeline._finite(row.get("state")),
        )
    return samples


def _meter_changes(lifetime, daily, today_start):
    """Choose one meter per direction and hour. Never add two meter deltas."""
    previous_state = None
    filled = 0.0
    for at in sorted(lifetime.keys() | daily.keys()):
        total, state = lifetime.get(at, (None, None))
        day, _ = daily.get(at, (None, None))
        if today_start is not None and at >= today_start and day is not None:
            yield at, day
        elif total is not None:
            # Recorder can book the whole gap at the first reading back.
            # Only deduct replacement energy when the states confirm that
            # the returned delta spans the gap (not an inverter reset).
            if (filled and previous_state is not None and state is not None
                    and math.isclose(state - previous_state, total, abs_tol=1e-6)):
                total = max(0.0, round(total - filled, 9))
            yield at, total
        elif day is not None:
            yield at, day
            filled += day
        if state is not None or total is not None:
            previous_state = state
            filled = 0.0


def _counter_hours(ports, start, stop, now, today_start, split_pairs, split_rows, ct_count):
    """Use HA's reset-aware kWh changes only for their exact UTC intervals."""
    daily, totals = power_flow.counter_sources(ports)
    today = power_flow.counter_states(daily, today_start) if today_start is not None else {}
    sources = totals.keys() | daily.keys()
    if not sources:
        return {}, today
    live = dict(today)
    powers = {e for pairs in split_pairs.values() for e, _ in pairs if e.startswith("sensor.")}
    if stop == now and (now.minute or now.second or now.microsecond):
        live.update(power_flow.counter_states({k: v for k, v in totals.items() if k not in today}))
    try:
        series = (
            asyncio.run(
                pipeline._ws_request(
                    {
                        "type": "recorder/statistics_during_period",
                        "statistic_ids": sorted(set(totals.values()) | set(daily.values()) | powers),
                        "start_time": (start - HOUR).isoformat(),
                        "end_time": stop.isoformat(),
                        "period": "hour",
                        "types": ["state", "change", "mean"],
                        "units": {"energy": "kWh", "power": "W"},
                    },
                    timeout=10,
                )
            )
            or {}
        )
    except (aiohttp.ClientError, OSError, RuntimeError, KeyError, ValueError):
        return {}, today
    # Read the UPS means in the same request as the meters, with no raw
    # history scan. Missing phases must not turn into a zero or a partial sum.
    means = {}
    for sensor in powers:
        means[sensor] = {}
        for sample in series.get(sensor, []):
            try:
                at = pipeline._stat_hour(sample["start"])
            except (KeyError, ValueError, TypeError, OverflowError, OSError):
                continue
            value = pipeline._finite(sample.get("mean"))
            if value is not None:
                means[sensor][at] = value
    if means:
        for at in set.intersection(*(set(m) for m in means.values())):
            values = {field: [means[e][at] * scale for e, scale in pairs]
                      for field, pairs in split_pairs.items()}
            if not ct_count or pipeline.valid_ct_parts(values["critical_load_kw"], ct_count):
                split_rows[at] = {field: sum(parts) for field, parts in values.items()}
    values = {}
    for key in sources:
        lifetime = _meter_samples(series.get(totals.get(key), []))
        day = _meter_samples(series.get(daily.get(key), []))
        prefer_day = today_start if key in today else None
        for at, change in _meter_changes(lifetime, day, prefer_day):
            if at + HOUR <= stop:
                values.setdefault(at, {})[key] = change
        # Only subtract a baseline from the very same live sensor.
        if stop == now and key in live:
            baseline = day if key in today else lifetime
            for at, (_, state) in baseline.items():
                if (at + HOUR < now < at + 2 * HOUR and state is not None
                        and 0 <= state <= live[key]):
                    values.setdefault(at + HOUR, {})[key] = round(live[key] - state, 9)
    if today_start is not None and now - today_start < HOUR:
        values.setdefault(today_start, {}).update(today)
    return values, today


def _period(ports, spans, load_archive, tz, now, counters, detail=False):
    # A partial comparison hour must never borrow the whole hour's energy.
    readings = [counters.get(at, {}) if end - at == HOUR or end == now else {} for at, end in spans]
    needed = [
        span
        for span, meter in zip(spans, readings, strict=True)
        if detail or power_flow.COUNTERS.keys() != meter.keys()
    ]
    archive = load_archive() if any(b - a == HOUR for a, b in needed) else {}
    fallback, failed = _read(ports, needed, archive, tz, now, detail)
    by_start = {at: row for (at, _), row in zip(needed, fallback, strict=True)}
    rows = []
    for (at, end), meter in zip(spans, readings, strict=True):
        seconds = (end - at).total_seconds()
        row = by_start.get(at, {"seconds": seconds})
        _overlay(row, meter)
        rows.append(row)
    return rows, failed


def _overlay(row, meter):
    """Replace just the available directions, preserving valid zero readings."""
    coverage = row.setdefault("coverage", {})
    counted = row.setdefault("meter_s", {})
    row["estimated"] = [k for k in row.get("estimated", []) if k not in meter]
    for port, keys in power_flow.DIRECTIONS.items():
        for key in keys:
            if key in meter:
                row[key] = meter[key]
                coverage[key] = counted[key] = row["seconds"]
            else:
                coverage.setdefault(key, row.get(port + "_s", 0))
        row[port + "_s"] = min(coverage[k] for k in keys)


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
    for field in ("coverage", "meter_s"):
        if rows and field in rows[0]:
            result[field] = {
                name: sum(r[field].get(name, 0) for r in rows)
                for names in power_flow.DIRECTIONS.values()
                for name in names
            }
    return result


def _routable(row):
    return not row.get("estimated") and all(
        row.get(port + "_s", 0) >= row["seconds"] - 0.001
        and all(row.get(k) is not None for k in keys)
        for port, keys in power_flow.DIRECTIONS.items()
    )


def _balance_routes(hours, totals):
    """Estimate paths for the diagram only. Meter totals remain the six margins."""
    if not hours or not _routable(totals) or not all(map(_routable, hours)):
        return None
    grid, solar, discharge = totals["import"], totals["solar"], totals["discharge"]
    charge, export, home = totals["charge"], totals["export"], totals["home"]
    # Prefer PV for exports. For charging, use PV left after the load and
    # exports, allowing for grid charging observed in the same hour.
    pv_export = pv_charge = 0.0
    for row in hours:
        pv_export += min(row["solar"], row["export"])
        surplus = max(0, row["solar"] - row["export"] - row["home"])
        pv_charge += min(row["solar"], row["charge"], max(surplus, row["charge"] - row["import"]))

    # Today's counters can replace individual hourly sums. Constrain the
    # estimates to those readings without inventing grid-to-grid transfers.
    lower = max(0, export - discharge)
    upper = min(export, solar, solar + grid - charge)
    if lower > upper + 1e-9:
        return None
    pv_export = max(lower, min(upper, pv_export))
    pv_charge = max(0, charge - grid, min(charge, solar - pv_export, pv_charge))
    routes = {
        "import": {"battery": charge - pv_charge},
        "solar": {"battery": pv_charge, "export": pv_export},
        "battery": {"export": export - pv_export},
    }
    remaining = {
        key: max(0, amount - sum(routes[key].values()))
        for key, amount in (("import", grid), ("solar", solar), ("battery", discharge))
    }
    available = sum(remaining.values())
    # Keep the signed discrepancy visible, never label it as battery losses.
    share = min(1, home / available) if available else 0
    for key, amount in remaining.items():
        routes[key]["home"] = amount * share
        routes[key]["gap"] = amount * (1 - share)
    if home > available:
        routes["gap"] = {"home": home - available}
    return routes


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
    ent = pipeline.resolve_entities(opts)
    ports = power_flow.power_ports(ent)
    split_rows = {}
    pairs = {field: pipeline._role_pairs(ent, field) for field in ("load_kw", "critical_load_kw")}
    if (pairs["load_kw"] == pairs["critical_load_kw"]
            or not all(e.startswith("sensor.") for parts in pairs.values() for e, _ in parts)):
        pairs = {}
    today_start = start if period == "day" and first == today else None
    ct_count = len(ent["ct_pairs"]) if ent.get("ct_backup") else 0
    counters, live_day = _counter_hours(ports, prior, stop, now, today_start, pairs, split_rows, ct_count)

    @cache
    def archive():
        return _archive(prior, stop)

    hours, failed = _period(ports, spans, archive, tz, now, counters, detail=period == "day")
    before, prior_failed = _period(ports, comparison, archive, tz, now, counters)
    detail = [r.pop("bins", None) for r in hours] if period == "day" else []
    totals = _sum(hours)
    if live_day and hours:
        _overlay(totals, live_day)
    # Never mix per-channel totals with shares from a shorter time window.
    # Preserve the live daily overrides only when all intervals are present.
    common = [row for row in hours if _routable(row)]
    route_totals = totals if len(common) == len(hours) else _sum(common)
    routes = _balance_routes(common, route_totals)
    have_readings = any(totals[k + "_s"] for k in ports)
    chart = [v for bins in detail for v in bins] if have_readings and all(detail) else []
    if chart and any(
        totals[key] is not None and not any(r.get(key) is not None for r in chart)
        for key in ("home", "solar", "import", "export")
    ):
        chart = []
    completed = [a for a, b in spans if b - a == HOUR]
    split = None
    if pairs and completed:
        if not counters and not split_rows:
            split_rows = archive()
        subtotal = totals if len(completed) == len(hours) else _sum(hours[:len(completed)])
        split = backup_split(split_rows, subtotal, completed)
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
        "routes": routes,
        "route_totals": route_totals if routes and route_totals is not totals else None,
        "backup_split": split,
        "previous": _sum(before),
        "rows": rows,
        "chart_rows": chart,
        "peak": peak,
        "average": totals["home"] * 3600 / totals["home_s"] if totals["home_s"] else None,
        "recorder_error": failed or prior_failed,
    }
