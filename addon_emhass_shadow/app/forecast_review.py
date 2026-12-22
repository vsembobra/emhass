"""Out-of-sample solar comparison and retrospective planning metrics."""

from collections import defaultdict
from datetime import datetime, timedelta

import learning
import numpy as np
import pandas as pd
import weather_models


def weather_weights(log, audit, now, tz):
    """Fit inverse MAE weights on earlier days. Keep Auto unless later days agree."""
    actual = learning.actual_series(audit, "pv").dropna().to_dict()
    models = list(weather_models.MODEL_IDS)
    rows = []
    since = now - timedelta(days=14)
    for entry in log:
        predictions = entry.get("weather_p50", {})
        if not all(len(predictions.get(m, [])) == len(entry["starts_utc"]) for m in models):
            continue
        issue = datetime.fromisoformat(entry["issue_utc"])
        for i, stamp in enumerate(entry["starts_utc"]):
            start = datetime.fromisoformat(stamp)
            if start <= issue or not since <= start < now or start not in actual:
                continue
            rows.append([start, actual[start], *(predictions[m][i] for m in models)])
    frame = pd.DataFrame(rows, columns=["start", "actual", *models]).dropna()
    days = sorted({s.astimezone(tz).date() for s in frame.start})
    result = {"status": "collecting", "days": len(days), "hours": int(frame.start.nunique()),
              "weights": {"auto": 1}}
    if not days:
        return result
    # Multiple vintages for one measured hour together carry one vote.
    errors = frame[models].sub(frame.actual, axis=0)
    hourly = errors.abs().groupby(frame.start).mean()
    result["mae_kw"] = hourly.mean().round(3).to_dict()
    if len(days) < 7 or len(hourly) < 24:
        return result
    split = days[len(days) // 2]
    train = hourly[hourly.index.tz_convert(tz).date < split]
    weights = 1 / train.mean().clip(lower=0.01)
    weights /= weights.sum()
    test = frame.start.dt.tz_convert(tz).dt.date >= split
    loss = (errors[test] @ weights).abs().groupby(frame.start[test]).mean()
    base = hourly.loc[loss.index, "auto"]
    gain = (base - loss).mean() / max(base.mean(), 1e-9)
    daily = (base - loss).groupby(loss.index.tz_convert(tz).date).mean()
    result.update(status="off", gain=round(float(gain), 4))
    if gain >= 0.02 and (daily > 0).mean() > 0.5:
        result.update(status="on", weights=weights.to_dict())
    return result


def horizons(log, audit, now, tz, pv_scope=None):
    """Average absolute errors within each measured hour before averaging across hours."""
    actual = {k: learning.actual_series(audit, k).dropna().to_dict() for k in ("load", "pv")}
    groups = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    night = {}
    since = now - timedelta(days=14)
    for entry in log:
        if entry.get("night_start_utc"):
            night[entry["night_start_utc"]] = entry
    for entry in log:
        issue = datetime.fromisoformat(entry["issue_utc"])
        day = issue.astimezone(tz).date()
        key = entry.get("night_start_utc")
        window = datetime.fromisoformat(key) if key and night[key] is entry else None
        for i, stamp in enumerate(entry["starts_utc"]):
            start = datetime.fromisoformat(stamp)
            if not since <= start < now or start <= issue:
                continue
            labels = []
            if start <= issue + timedelta(hours=4):
                labels.append("next4")
            offset = (start.astimezone(tz).date() - day).days
            if offset in (0, 1):
                labels.append("today" if offset == 0 else "tomorrow")
            if window and window <= start < window + timedelta(hours=24):
                labels.append("night")
            for target, measured in actual.items():
                if target == "pv" and (
                    entry.get("pv_available") is False or (pv_scope and entry.get("pv_scope") != pv_scope)
                ):
                    continue
                values = entry.get(f"{target}_p50_used") or []
                if start in measured and i < len(values) and values[i] is not None:
                    for label in labels:
                        groups[label][target][start].append(abs(measured[start] - values[i]))
    return {
        label: {k: {"mae_kw": round(float(np.mean([np.mean(v) for v in by_hour.values()])), 3),
                    "hours": len(by_hour)} for k, by_hour in targets.items()}
        for label, targets in groups.items()
    }


def savings(plan, hours, hindsight_cost):
    """Import cost avoided vs the same measured net demand without a battery."""
    prices = np.asarray(plan.get("prices", [])[:24], dtype=float)
    columns = ["load_kw", "pv_measured_kw", "grid_power_kw_raw_sign"]
    if (len(hours) != 24 or len(prices) != 24 or "raw_grid_status" not in hours
            or not hours.raw_grid_status.eq("up").fillna(False).all()
            or plan.get("savings_day1") is None or not set(columns).issubset(hours)):
        return None
    values = hours[columns].to_numpy(dtype=float, na_value=np.nan)
    if not np.isfinite(values).all() or not np.isfinite(prices).all():
        return None
    load, pv, grid = values.T
    baseline = float(np.maximum(0, load - pv) @ prices)
    measured = float(np.maximum(0, grid) @ prices)
    actual = baseline - measured
    planned = plan["savings_day1"]
    # Charge left over or taken from before the window is not priced: shown apart.
    soc = pd.to_numeric(hours.get("soc_mean", pd.Series(dtype=float)), errors="coerce").dropna()
    result = {"baseline": round(baseline, 2), "cost": round(measured, 2),
              "planned": planned, "actual": round(actual, 2),
              "soc_change_pct": round(float(soc.iloc[-1] - soc.iloc[0]) * 100) if len(soc) == 24 else None}
    if hindsight_cost is not None:
        hindsight = baseline - hindsight_cost
        result.update(hindsight=round(hindsight, 2), forecast_delta=round(hindsight - planned, 2),
                      execution_delta=round(actual - hindsight, 2))
    return result
