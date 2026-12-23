"""Read-only, local-calendar PV yields from MPPT Recorder histories."""

import hashlib
import json
import math
import threading
from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

import charts
import data_store
import pandas as pd
import pipeline
import pv_periods
import settings_lists
import shading

HOUR = timedelta(hours=1)
MAX_HOLD = timedelta(minutes=10)
MAX_DIFFERENCE = 0.03
_LOCK = threading.Lock()
_live = {}


def _samples(rows, scales):
    # Minimal history carries attributes on the initial state. Never assume
    # watts for an unknown unit or mix values across a change of unit.
    units = {u for row in rows if (u := row.get("attributes", {}).get("unit_of_measurement"))}
    if len(units) != 1 or (scale := scales.get(units.pop())) is None:
        return []
    return pipeline.gauge_samples(rows, scale)


def _meter(rows, start, end):
    samples = _samples(rows, {"Wh": 0.001, "kWh": 1})
    base = previous = None
    for at, value in samples:
        if at >= end:
            break
        if at <= start:
            base = previous = value
            continue
        if base is None or base < 0 or value is None or value < 0:
            return None
        if value < previous:
            # Today Production can still show yesterday at midnight. Accept
            # only its first reset to zero before any new production.
            if value != 0 or previous != base or at - start > timedelta(minutes=15):
                return None
            base = 0
        previous = value
    return previous - base if base is not None and base >= 0 else None


def _integrate(rows, hours, end, daylight):
    """Integrate the step function recorded by HA, splitting at elapsed hours."""
    samples = _samples(rows, {"W": 0.001, "kW": 1})
    values = [0.0] * len(hours)
    covered = [0.0] * len(hours)
    start = hours[0]
    samples.append((end, None))
    for (at, power), (until, _) in pairwise(samples):
        left, right = max(at, start), min(until, end)
        if right <= left or power is None or power < 0:
            continue
        # Recorder stores transitions, not polls. Zero can last all night.
        # Do not extend a frozen positive reading through an outage.
        if power > 0 and right - at > MAX_HOLD:
            continue
        while left < right:
            i = (left - start) // HOUR
            stop = min(right, hours[i] + HOUR)
            seconds = (stop - left).total_seconds()
            values[i] += power * seconds / 3600
            covered[i] += seconds
            left = stop
    missing = 0.0
    for i, hour in enumerate(hours):
        if hour in daylight or values[i] > 0:
            missing += max(0, (min(hour + HOUR, end) - hour).total_seconds() - covered[i])
        if not covered[i]:
            values[i] = None
    return _array(values, missing)


def _array(values, missing, estimated=False):
    valid = [x for x in values if x is not None]
    raw = math.fsum(valid) if valid else None
    if missing > 1e-6 and raw == 0:
        # Night-time zeros alone are not a measurement of the day's yield.
        raw = None
    return {
        "raw": raw,
        "kwh": raw,
        "hours": values,
        "partial": raw is None or missing > 1e-6,
        "missing_s": round(missing, 2),
        "estimated": estimated,
    }


def _load_statistics(arrays, start, stop):
    # A sensor from another domain can also have a numeric mean. Check
    # the native power unit before requesting HA's conversion to watts.
    ids = []
    for array in arrays:
        sensor = array.get("mppt")
        if not sensor:
            continue
        try:
            attrs = pipeline.ha_get(f"/api/states/{sensor}", timeout=5)["attributes"]
        except (OSError, KeyError, ValueError):
            continue
        if attrs.get("unit_of_measurement") in ("W", "kW"):
            ids.append(sensor)
    return pipeline.fetch_statistics(start, stop, ids) if ids else {}


def _statistics(rows, hours, daylight):
    # HA statistics have already been converted to W. They cannot prove
    # within-hour coverage, so never calibrate them against the meter.
    means = {}
    for row in rows:
        watts = row.get("mean")
        if isinstance(watts, (int, float)) and math.isfinite(watts) and watts >= 0:
            means[pipeline._stat_hour(row["start"])] = watts / 1000
    values = []
    missing = 0.0
    for h in hours:
        # Statistics are UTC hours. Weight both overlaps for fractional zones.
        first = h.replace(minute=0)
        fraction = h.minute / 60
        value = means.get(first)
        if fraction:
            following = means.get(first + HOUR)
            value = (
                value * (1 - fraction) + following * fraction
                if value is not None and following is not None
                else None
            )
        if value is None and h in daylight:
            missing += 3600
        values.append(value)
    return _array(values, missing, True)


def _reconcile(parts, meter, wired, live):
    raw = math.fsum(a["raw"] or 0 for a in parts)
    delta = meter - raw if meter is not None else None
    if any(a["partial"] for a in parts):
        status = "partial"
    elif any(a["estimated"] for a in parts):
        status = "estimated"
    elif not wired:
        status = "unwired"
    elif meter is None:
        status = "invalid"
    elif live:
        status = "live"
    elif abs(delta) > MAX_DIFFERENCE * meter + 1e-9 or not raw and meter:
        status = "mismatch"
    else:
        status = "matched"
        factor = meter / raw if raw else 1
        for a in parts:
            a["kwh"] = a["raw"] * factor
            a["hours"] = [v * factor if v is not None else None for v in a["hours"]]
    return {"raw": raw, "meter": meter, "delta": delta, "status": status}


def _day(opts, arrays, meters, start, end, live, history, stats):
    local = start.astimezone(ZoneInfo(opts["time_zone"]))
    hours = list(pd.date_range(start, end, freq="h", inclusive="left").to_pydatetime())
    daylight = set(charts.daylight_hours(pd.Timestamp(local), opts, pd.DataFrame())) & set(hours)
    if start.minute:
        # A non-integral UTC offset puts the audit grid between local hours.
        daylight = set(hours)
    readings = []
    for a in arrays:
        key = a.get("mppt")
        rows = history.get(key, [])
        if not rows and stats.get(key):
            result = _statistics(stats[key], hours, daylight)
        else:
            result = _integrate(rows, hours, end, daylight)
        readings.append(result)
    checks = []
    for name, sensor in meters.items():
        parts = [v for a, v in zip(arrays, readings) if a["inverter"] == name]
        if parts:
            meter = _meter(history.get(sensor, []), start, end) if sensor else None
            checks.append(dict(name=name, **_reconcile(parts, meter, bool(sensor), live)))
    labels = [h.astimezone(local.tzinfo).strftime("%H:%M") for h in hours]
    if len(set(labels)) != len(labels):
        labels = [h.astimezone(local.tzinfo).strftime("%H:%M %z") for h in hours]
    return {
        "date": local.date().isoformat(),
        "labels": labels,
        "arrays": readings,
        "meters": checks,
        "partial": any(a["partial"] for a in readings),
        "live": live,
    }


def limited_dates(days, zone):
    """A missing or incomplete forecasting audit must not hide actual PV yields."""
    if not data_store.exists(pipeline.DATA / "hourly_audit.jsonl"):
        return []
    try:
        audit = pipeline._read_audit()
        limited = charts.throttled_hours(audit)
        dates = set(limited.index[limited].tz_convert(zone).strftime("%Y-%m-%d"))
        return [d["date"] for d in days if d["date"] in dates]
    except (OSError, ValueError, TypeError, KeyError, EOFError, AttributeError):
        return []


def _dated_row(day, arrays, meters, opts):
    """Apply amended dates to a copy. Keep the detailed Recorder cache intact."""
    date = day["date"]
    versions = pv_periods.versions(opts)
    active = {pv_periods.identity(a): a for a in versions if pv_periods.active(a, date)}
    parts = []
    readings = iter(day["arrays"])
    complete_layout = len(day["arrays"]) == len(arrays)
    for array in arrays:
        a = active.get(pv_periods.identity(array))
        if not a:
            if complete_layout:
                next(readings)  # legacy cache includes inputs which were idle
            parts.append({
                "raw": None, "kwh": None, "hours": [None] * len(day["labels"]),
                "inactive": True, "partial": False, "estimated": False, "kwp": None,
            })
            continue
        saved = next(readings)
        # A matched cache stores adjusted hourly values. Undo that adjustment
        # before reconciling the subset installed on the selected day.
        ratio = saved["raw"] / saved["kwh"] if saved["kwh"] else 1
        parts.append(dict(saved, kwp=a["kwp"], kwh=saved["raw"],
                          hours=[v * ratio if v is not None else None for v in saved["hours"]]))
    checks = []
    for check in day["meters"]:
        name = check["name"]
        wired = [p for a, p in zip(arrays, parts) if a["inverter"] == name and not p.get("inactive")]
        if wired:
            checks.append(dict(name=name, **_reconcile(wired, check["meter"], bool(meters[name]), day["live"])))
    return dict(day, arrays=parts, meters=checks, partial=any(p["partial"] for p in parts),
                pv_change=date in pv_periods.boundaries(opts))


def report(opts, selected="", days=1, now=None):
    """Read one day or a trailing window. Never download a month of raw data at once."""
    global _live
    arrays = shading.arrays(opts)
    if not any(a.get("mppt") for a in pv_periods.versions(opts)):
        return {"status": "setup"}
    if not opts.get("time_zone"):
        return {"status": "timezone"}
    zone = ZoneInfo(opts["time_zone"])
    now = (now or datetime.now(UTC)).astimezone(UTC)
    today = now.astimezone(zone).date()
    last = (
        today - timedelta(days=1)
        if selected == "yesterday"
        else date.fromisoformat(selected)
        if selected
        else today
    )
    if not 1 <= days <= 30 or last > today or last.year < 1970:
        raise ValueError("Invalid calendar range")
    first = (last - timedelta(days=days-1)).isoformat()
    for old in opts.get("pv_history") or []:
        if old["until"] <= first or (old.get("start") or "") > last.isoformat():
            continue
        if not any(pv_periods.identity(a) == pv_periods.identity(old) for a in arrays):
            arrays.append(dict(old, retired=True))
    if not any(a.get("mppt") for a in arrays):
        return {"status": "setup"}
    master = opts.get("inverter_name") or settings_lists.MASTER_INVERTER_NAME
    arrays[0]["inverter"] = opts.get("panel_inverter")
    arrays = [dict(a, inverter=a.get("inverter") or master) for a in arrays]
    inverters = {master: opts, **{e["name"]: e for e in opts.get("extra_inverters") or []}}
    meters = {name: inv.get("entity_pv_counter") or "" for name, inv in inverters.items()}
    meters = {k: v if v.lower() != "none" else "" for k, v in meters.items()}
    try:
        settings_lists.check_pv_meters(opts, [a.get("mppt") for a in arrays])
    except settings_lists.WiringError:
        return {"status": "wiring"}
    ids = [a.get("mppt") for a in arrays] + list(meters.values())
    ids = [key for key in ids if key]
    if (
        len(set(ids)) != len(ids)
        or any(not key.startswith("sensor.") for key in ids)
        or any(a["inverter"] not in meters for a in arrays)
    ):
        return {"status": "wiring"}

    def cache_root(layout):
        identity = [
            str(zone), opts.get("latitude"), opts.get("longitude"), meters,
            [(a.get("mppt"), a["inverter"]) for a in layout],
        ]
        scope = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:20]
        return pipeline.DATA / "array_energy" / scope

    root = cache_root(arrays)
    dated = bool(pv_periods.latest(opts))
    result = []
    statistics = {}
    with _LOCK:
        for offset in range(days):
            day = last - timedelta(days=offset)
            start = datetime.combine(day, time.min, zone).astimezone(UTC)
            stop = datetime.combine(day + timedelta(days=1), time.min, zone).astimezone(UTC)
            live = day == today
            layout = arrays
            if dated:
                active = {pv_periods.identity(a) for a in pv_periods.versions(opts)
                          if pv_periods.active(a, day.isoformat())}
                layout = [a for a in arrays if pv_periods.identity(a) in active]
            directory = cache_root(layout) if len(layout) != len(arrays) else root
            path = directory / (day.isoformat() + ".json")
            if (
                live
                and _live.get("path") == path
                and timedelta() <= now - _live["at"] < timedelta(minutes=3)
            ):
                result.append(_live["row"])
                continue
            if not live and data_store.exists(path):
                result.append(data_store.read_json(path))
                continue
            if not live and directory != root and data_store.exists(root / path.name):
                # Legacy caches also stored idle inputs before commissioning.
                result.append(data_store.read_json(root / path.name))
                continue
            end = min(stop, now)
            sensors = [a["mppt"] for a in layout if a.get("mppt")]
            inputs = sensors + [m for m in meters.values() if m]
            history = pipeline.fetch_history(start - MAX_HOLD, end, inputs) if inputs else {}
            if not live and directory not in statistics and any(not history.get(key) for key in sensors):
                try:
                    statistics[directory] = _load_statistics(layout, start - timedelta(days=days), stop)
                except Exception:
                    statistics[directory] = {}
            stats = statistics.get(directory)
            row = _day(opts, layout, meters, start, end, live, history, stats or {})
            if live:
                _live = {"at": now, "path": path, "row": row}
            elif any(a["raw"] is not None for a in row["arrays"]):
                # Preserve detailed readings, including known gaps, before
                # Recorder purges them. Allow late statistics to arrive first.
                if not row["partial"] or (now - stop >= HOUR and stats is None):
                    data_store.write_json(path, row)
            result.append(row)
    if dated:
        result = [_dated_row(row, arrays, meters, opts) for row in result]
    return {"status": "ok", "today": today.isoformat(), "arrays": arrays, "days": result[::-1]}
