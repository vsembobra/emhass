"""PV installation history. Local dates, inclusive start and exclusive end."""

import hashlib
import json
from datetime import date, timedelta

import data_store
import pandas as pd


def identity(a):
    return a.get("mppt") or a.get("name")


def arrays(opts):
    main = {"name": opts.get("panel_name") or "PV", "mppt": opts.get("panel_mppt")}
    for key in ("kwp", "tilt_deg", "azimuth_deg"):
        main[key] = opts.get("panel_" + key)
    if opts.get("panel_tilt_schedule"):
        main["tilt_schedule"] = opts["panel_tilt_schedule"]
    rows = [dict(main, start=opts.get("panel_start")), *(opts.get("extra_pv_arrays") or [])]
    result = []
    for row in rows:
        previous = max(
            (a["until"] for a in opts.get("pv_history") or [] if identity(a) == identity(row)),
            default="",
        )
        start = row.get("start") or previous or opts.get("_pv_starts", {}).get(row.get("mppt"))
        item = dict(row)
        if start:
            item["start"] = start
        else:
            item.pop("start", None)
        result.append(item)
    return result


def versions(opts):
    return arrays(opts) + (opts.get("pv_history") or [])


def active(a, day):
    return (a.get("start") or "") <= day and (not a.get("until") or day < a["until"])


def capacity(opts, day):
    return round(sum(float(a["kwp"]) for a in versions(opts) if active(a, day)), 4)


def notices(opts):
    detected = opts.get("_pv_starts", {})
    changes = {}
    for a in arrays(dict(opts, _pv_starts={})):
        sensor = a.get("mppt")
        if a.get("start") or sensor not in detected:
            continue
        day = detected[sensor]
        before = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
        changes[sensor] = {
            "date": day,
            "before": capacity(opts, before),
            "after": capacity(opts, day),
        }
    return changes


def boundaries(opts):
    return sorted({a[k] for a in versions(opts) for k in ("start", "until") if a.get(k)})


def latest(opts):
    return max(boundaries(opts), default="")


def signature(opts):
    panels = versions(opts)
    seasonal = any(a.get("tilt_schedule") for a in panels)
    if not seasonal and not latest(opts):
        return None  # Keep legacy forecasts and bundles comparable.
    rows = sorted(
        (
            a.get("start") or "",
            a.get("until") or "",
            float(a["kwp"]),
            float(a["tilt_deg"]),
            float(a["azimuth_deg"]),
        ) + ((a.get("tilt_schedule") or "",) if seasonal else ())
        for a in panels
    )
    return hashlib.sha256(json.dumps([opts.get("time_zone"), rows]).encode()).hexdigest()[:20]


def compatible(folder, opts):
    marker = folder / "pv_periods.json"
    try:
        saved = json.loads(marker.read_text()) if marker.exists() else None
    except (OSError, ValueError):
        return False
    return saved == signature(opts)


def local_dates(index, opts):
    return index.tz_convert(opts.get("time_zone") or "UTC").strftime("%Y-%m-%d")


def detect(opts, power):
    """Require actual zero observations next to producing peers, never a data gap."""
    days = (power.index + pd.Timedelta(minutes=30)).tz_convert(opts["time_zone"]).normalize()
    sizes = {a["mppt"]: float(a["kwp"]) for a in arrays(opts) if a.get("mppt")}
    fraction = power.div(pd.Series(sizes))
    starts = {}
    for sensor in power:
        peak = fraction[sensor].groupby(days).max()
        producing = peak[peak >= 0.01]
        if len(producing) < 3:
            continue
        first = producing.index[0]
        if producing.index[2] > first + pd.DateOffset(days=6):
            continue
        peer = fraction.drop(columns=sensor).max(axis=1)
        zero = (power[sensor].eq(0) & peer.ge(0.1)).groupby(days).sum().ge(2)
        before = zero.loc[(zero.index < first) & (zero.index >= first - pd.DateOffset(days=21))]
        if before.sum() >= 7 and before[before].index[-1] >= first - pd.DateOffset(days=2):
            starts[sensor] = first.date().isoformat()
    return starts


def _path(root, opts):
    binding = [opts.get(k) or "" for k in ("latitude", "longitude", "time_zone", "entity_pv_power")]
    scope = hashlib.sha256(json.dumps(binding).encode()).hexdigest()[:20]
    return root / f"pv_starts_{scope}.json"


def load(root, opts):
    try:
        saved = data_store.read_json(_path(root, opts))
        if isinstance(saved, dict):
            opts["_pv_starts"] = saved
    except (OSError, ValueError):
        pass
    return opts


def remember(root, opts, power):
    """Keep the first reliable evidence even after it leaves the rolling window."""
    saved = dict(opts.get("_pv_starts", {}))
    dates = local_dates(power.index + pd.Timedelta(minutes=30), opts)
    for a in arrays(opts):
        key = a.get("mppt")
        if key in saved and key in power:
            earlier = power.loc[dates < saved[key], key].ge(0.01 * float(a["kwp"]))
            if earlier.any():
                del saved[key]  # a backfill revealed a repair, not commissioning
    for sensor, start in detect(opts, power).items():
        saved[sensor] = min(start, saved.get(sensor, start))
    if saved != opts.get("_pv_starts", {}):
        data_store.write_json(_path(root, opts), saved)
        opts["_pv_starts"] = saved
