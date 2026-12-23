"""Observe daily energy without feeding experimental estimates back to the plan."""

import learning
import numpy as np
import pandas as pd

WINDOW = 14
MIN_DAYS = 7


def classify(chunk, max_charge_kw=None):
    """Valid daylight measurements and the mask of lower bounds, or None."""
    import charts
    import pipeline

    if chunk.empty or not {"pv_measured_kw", "pv_filter"}.issubset(chunk):
        return None
    limited = charts.throttled_hours(chunk).fillna(False)
    daylight = chunk.pv_filter.isin(["keep", "grid_quality"])
    if "solar_elevation_deg" in chunk:
        daylight &= chunk.solar_elevation_deg.gt(10)
    limited |= daylight & pipeline.pv_sink_limited_mask(chunk, max_charge_kw)
    valid = learning.pv_target_mask(chunk) | chunk.pv_filter.eq("outside_daylight")
    valid |= limited & chunk.pv_filter.isin(["possible_curtailment", "grid_quality"])
    y = pd.to_numeric(chunk.pv_measured_kw, errors="coerce").to_numpy(dtype=float, na_value=np.nan)
    if not valid.fillna(False).all() or not np.isfinite(y).all() or (y < 0).any():
        return None
    return y, limited.to_numpy(dtype=bool)


def _positions(entry, hours):
    index = pd.to_datetime(entry["starts_utc"], utc=True)
    positions = index.get_indexer(hours)
    return positions if len(hours) and (positions >= 0).all() else None


def observe(log, entry, audit, site, tz, base, lower, upper, blocked):
    """Score the same installation's last pre-sunrise run per completed local day."""
    import charts

    issue = pd.Timestamp(entry["issue_utc"])
    today = issue.tz_convert(tz).normalize()
    since = today - pd.DateOffset(days=WINDOW)
    runs = sorted(
        (
            (pd.Timestamp(r["issue_utc"]), r)
            for r in reversed(log)
            if r.get("pv_available") is not False
        ),
        key=lambda pair: pair[0],
        reverse=True,
    )
    errors, paired, shadow = [], [], []
    total = planned = limited_min = limited_day_min = 0.0
    limited_hours = limited_days = 0
    for day in pd.date_range(since, today, inclusive="left"):
        cutoff = charts.sun_cutoff(day, site)
        run = next((r for t, r in runs if t < cutoff and t < issue), None)
        if not run or not run.get("pv_p50_used"):
            continue
        hours = charts.daylight_hours(day, site, audit)
        positions = _positions(run, hours)
        if positions is None or positions.max() >= len(run["pv_p50_used"]):
            continue
        pred = np.asarray(run["pv_p50_used"], dtype=float)[positions]
        measured = classify(audit.reindex(hours), site.get("max_charge_kw"))
        if measured is None or not np.isfinite(pred).all() or (pred < 0).any():
            continue
        actual, mask = measured
        error = float(pred.sum() - actual.sum())
        if mask.any():
            limited_days += 1
            limited_hours += int(mask.sum())
            limited_min += float(np.maximum(actual[mask] - pred[mask], 0).sum())
            limited_day_min += max(0, -error)
            continue
        errors.append(abs(error))
        total += float(actual.sum())
        planned += float(pred.sum())
        daily = (run.get("source_summary") or {}).get("daily") or {}
        trial = daily.get("trial")
        if trial and trial.get("date") == str(day.date()) and trial.get("kwh") is not None:
            paired.append(abs(error))
            shadow.append(abs(trial["kwh"] - float(actual.sum())))

    def mae(values):
        return round(float(np.mean(values)), 2) if values else None

    report = {
        "days": len(errors),
        "window": WINDOW,
        "bias_pct": round(100 * (planned / total - 1), 1) if total else None,
        "mae_kwh": mae(errors),
        "limited_days": limited_days,
        "limited_hours": limited_hours,
        "limited_min_kwh": round(limited_min, 2),
        "limited_day_min_kwh": round(limited_day_min, 2),
        "shadow_days": len(shadow),
        "shadow_mae_kwh": mae(shadow),
        "paired_mae_kwh": mae(paired),
        "trial": None,
    }
    if blocked or len(errors) < MIN_DAYS or planned <= 0:
        return report
    # Only the total is saved. An earlier forecast cannot be scored on its own training days.
    day = today if issue < charts.sun_cutoff(today, site) else today + pd.DateOffset(days=1)
    hours = charts.daylight_hours(day, site, audit)
    idx = _positions(entry, hours)
    if idx is not None and hours[0] > issue:
        scale = np.clip(total / planned, 0.7, 1.4)
        curve = np.clip(
            np.asarray(base)[idx] * scale, np.asarray(lower)[idx], np.asarray(upper)[idx]
        )
        if np.isfinite(curve).all():
            report["trial"] = {"date": str(day.date()), "kwh": round(float(curve.sum()), 3)}
    return report
