"""Read-only MPPT comparison by solar position for the panel and offline lab."""

import learning
import numpy as np
import pandas as pd
import pvlib
import tilt
from pv_periods import arrays

from emhass.pv_quantiles import PvGeometry, clear_sky_power_kw

MIN_DAYS = 5
DEFICIT = 0.20
REPEAT = 0.70
SILENT_DAYS = 7


def cells(samples):
    """One vote per local date per 15° azimuth × 10° elevation bin."""
    daily = samples.groupby(["az", "el", "date"]).median().reset_index()
    hit_hours = samples.loc[samples.loss >= DEFICIT].groupby(["az", "el"]).hour.unique()
    result = []
    for (az, el), group in daily.groupby(["az", "el"]):
        days = len(group)
        hits = int((group.loss >= DEFICIT).sum())
        result.append(
            {
                "az": int(az),
                "el": int(el),
                "days": days,
                "hits": hits,
                "deficit": round(100 * group.loss.median()),
                "hour": int(group.hour.median()),
                "hit_hours": sorted(map(int, hit_hours.get((az, el), []))),
                "first": str(group.date.min()),
                "last": str(group.date.max()),
                "suspect": days >= MIN_DAYS and hits >= REPEAT * days,
            }
        )
    return result


def hourly_power(stats, ids, index, parse_hour):
    power = (
        pd.DataFrame(
            {
                key: {parse_hour(r["start"]): r.get("mean") for r in stats.get(key, [])}
                for key in ids
            },
            index=index,
            dtype=float,
        )
        / 1000
    )
    # Reject frozen positive readings, including the first hour of a plateau.
    repeated = power.eq(power.shift()) & power.gt(0)
    power = power.mask(repeated | repeated.shift(-1, fill_value=False))
    return power


def operating_power(opts, power):
    """Mask unused inputs and long zero-output periods, separately per array."""
    dates = (power.index + pd.Timedelta(minutes=30)).tz_convert(opts["time_zone"]).date
    sizes = {a["mppt"]: float(a["kwp"]) for a in arrays(opts) if a.get("mppt")}
    power = power.copy()
    for a in arrays(opts):
        if a.get("start") and a.get("mppt") in power:
            power.loc[dates < pd.Timestamp(a["start"]).date(), a["mppt"]] = np.nan
    fraction = power.div(pd.Series(sizes))
    peaks = fraction.groupby(dates).max()
    clean = power.copy()
    activity = {}
    for key in power:
        # Ignore standby noise when locating first production. Keep the whole
        # first day, including any real morning shadow before startup.
        started = peaks[key].ge(0.01)
        first = started.idxmax() if started.any() else None
        leading = ~started.cummax()
        clean.loc[leading.reindex(dates).to_numpy(), key] = np.nan

        # Require zero in at least two hours when a peer is producing.
        # A gap is not a vote. Any generation ends a run, even on a dim day.
        peer = fraction.drop(columns=key).max(axis=1)
        observed = (power[key].eq(0) & peer.ge(0.10)).groupby(dates).sum().ge(2)
        silent = []
        zero = observed & peaks[key].eq(0) & ~leading
        for _, group in zero[zero].groupby(peaks[key].gt(0).cumsum()):
            if len(group) >= SILENT_DAYS:
                start, end = group.index[0], group.index[-1]
                clean.loc[(dates >= start) & (dates <= end), key] = np.nan
                silent.append({"first": str(start), "last": str(end), "days": len(group)})
        activity[key] = {
            "first": str(first) if first else None,
            "leading_days": int((observed & leading).sum()),
            "silent": silent,
        }
    return clean, activity


def season(month):
    """First month of the three-month period, including December through February."""
    return ((month // 3 * 3 - 1) % 12) + 1


def _summary(samples):
    return {"hours": len(samples), "days": int(samples.date.nunique()), "cells": cells(samples)}


def analyze(opts, audit, stats, parse_hour):
    """HA statistics are hourly means requested in watts. Missing is never zero."""
    configured = arrays(opts)
    wired = [a for a in configured if a.get("mppt")]
    ids = [a["mppt"] for a in wired]
    if len(ids) < 2 or len(set(ids)) != len(ids):
        return {"status": "setup"}
    if audit.empty:
        return {"status": "empty"}
    audit = audit[~audit.index.duplicated(keep="last")].sort_index()
    power = hourly_power(stats, ids, audit.index, parse_hour)
    limited = audit.get("possible_pv_curtailment", pd.Series(False, index=audit.index))
    valid = learning.pv_target_mask(audit) & ~limited.astype("boolean").fillna(True)
    power = power.where(np.isfinite(power) & power.ge(0))
    count = power.count(axis=1)
    delta = power.sum(axis=1) - audit.pv_measured_kw
    tolerance = 0.1 + 0.1 * audit.pv_measured_kw
    # Partial sums may fall below the site total when a sensor is missing.
    valid &= (delta <= tolerance) & ((count < len(configured)) | (delta >= -tolerance))
    # Use full days to establish operation, including hours excluded from
    # shade scoring. Check station totals before masking individual inputs.
    power, activity = operating_power(opts, power.where(delta <= tolerance))
    power = power.loc[valid & (count >= 2)]
    if power.empty:
        return {"status": "empty"}
    mid = power.index + pd.Timedelta(minutes=30)
    lat, lon = float(opts["latitude"]), float(opts["longitude"])
    sun = pvlib.location.Location(lat, lon).get_solarposition(mid)
    local = mid.tz_convert(opts["time_zone"])
    bins = pd.DataFrame(
        {
            "az": (sun.azimuth.to_numpy() // 15 * 15).astype(int),
            "el": (sun.apparent_elevation.to_numpy() // 10 * 10).astype(int),
            "date": local.date,
            "hour": local.hour,
        },
        index=power.index,
    )
    ratios = {}
    for a in wired:
        geometry = PvGeometry(
            lat, lon, float(a["tilt_deg"]), float(a["azimuth_deg"]), float(a["kwp"]),
            tilt_changes=tilt.changes(opts, a),
            tilt_schedule=a.get("tilt_schedule") or "", time_zone=opts["time_zone"],
        )
        clear = clear_sky_power_kw(geometry, mid).to_numpy()
        ratios[a["mppt"]] = power[a["mppt"]] / np.where(clear >= 0.1 * geometry.kwp, clear, np.nan)
    ratio = pd.DataFrame(ratios).where(bins.el >= 10)
    ratio = ratio.where(ratio <= 1.35)
    # Use the same bright hours for both sides of a pair to avoid selecting
    # only hours when the comparison input outperforms the target.
    result = []
    for a in wired:
        key = a["mppt"]
        # A productive peer is evidence against shared heavy cloud, not proof of clear sky.
        peer = ratio.drop(columns=key).median(axis=1)
        loss = (1 - ratio[key] / peer.where(peer > 0)).clip(lower=0)
        loss = loss.where((peer >= 0.65) | (ratio[key] >= 0.65))
        samples = bins.assign(loss=loss).dropna()
        periods = season(local.month)[loss.notna().to_numpy()]
        result.append(
            {
                "name": a["name"],
                "sensor": key,
                "activity": activity[key],
                **_summary(samples),
                "seasons": {
                    str(m): _summary(samples.loc[periods == m])
                    for m in (12, 3, 6, 9)
                },
            }
        )
    by_sensor = {row["sensor"]: row for row in result}
    result = [
        by_sensor.get(a.get("mppt"), {"name": a["name"], "sensor": None, "cells": [], "days": 0, "hours": 0})
        for a in configured
    ]
    return {
        "status": "ok",
        "arrays": result,
        "min_days": MIN_DAYS,
        "threshold": round(100 * DEFICIT),
        "repeat": round(100 * REPEAT),
        "unlinked": len(configured) - len(wired),
    }
