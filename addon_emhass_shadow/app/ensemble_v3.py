"""Residual PV ensemble shared by live planning and offline replay."""

from itertools import combinations
from math import isfinite

import numpy as np
import pandas as pd
import pvlib

DAY = pd.Timedelta(days=1)
NEAR = pd.Timedelta(hours=4)
CORE = ["P50", "physical", "cloud", "azimuth", "elevation"]
OPTIONAL = ("mppt", "weather", "solcast")


def meta_features(d, inputs):
    # Predict the residual of P50 from disagreement, solar position and cloud.
    x = d[inputs].to_numpy()
    cloud = d.cloud.to_numpy()[:, None] / 100
    sun = np.sin(np.deg2rad(d.elevation.to_numpy()))[:, None]
    east = np.sin(np.deg2rad(d.azimuth.to_numpy()))[:, None]
    gaps = x[:, 1:] - x[:, :1]
    return np.column_stack(
        [
            gaps,
            gaps * cloud,
            gaps * east,
            gaps * sun,
            x[:, :1] * cloud,
            x[:, :1] * east,
            x[:, :1] * sun,
        ]
    )


def ready(frame):
    return len(frame) >= 100 and frame.index.normalize().nunique() >= 21


def predict(past, day, inputs, issue):
    features = meta_features(past, inputs)
    age = np.asarray((issue - past.index) / DAY)
    rhs = features.T * np.exp2(-age / 60)
    penalty = 20 * np.eye(features.shape[1])
    residual = (past.target - past.P50).to_numpy(dtype=float, copy=True)
    exact = ~past.bound.to_numpy() if "bound" in past else np.ones(len(past), dtype=bool)
    coef = np.linalg.solve(
        rhs[:, exact] @ features[exact] + penalty, rhs[:, exact] @ residual[exact]
    )
    if not exact.all():
        # One conservative update. A lower bound above the fitted value
        # proves a shortfall. All other bounds contribute zero gradient.
        residual[~exact] = np.maximum(residual[~exact], features[~exact] @ coef)
        coef = np.linalg.solve(rhs @ features + penalty, rhs @ residual)
    return day.P50.to_numpy() + meta_features(day, inputs) @ coef


def _value(curve, i):
    if curve and i < len(curve):
        v = curve[i]
        if isinstance(v, (int, float)) and isfinite(v) and v >= 0:
            return v
    return np.nan


def _row(entry, i, key):
    return {
        "P50": _value(entry["pv"]["p50"], i),
        "physical": _value(entry.get("physical_kw"), i),
        "cloud": _value(entry.get("cloud_pct"), i),
        "mppt": _value(entry.get("shadow_mppt"), i)
        if key and key == entry.get("mppt_key")
        else np.nan,
        "weather": _value(entry.get("weather_kw"), i),
        "solcast": _value((entry.get("solcast") or {}).get("p50"), i),
    }


def _groups(entry):
    issue = pd.Timestamp(entry["issue_utc"])
    for i, stamp in enumerate(entry["starts_utc"]):
        t = pd.Timestamp(stamp)
        lead = t - issue
        if lead > DAY:
            break
        if lead > pd.Timedelta(0):
            yield "near" if lead <= NEAR else "ahead", t, i


def apply(log, entry, actual, reference, lower, upper, site, bounds=None):
    """Use the latest advance issue per hour and lead band, never a revised actual."""
    cutoff = pd.Timestamp(entry["issue_utc"]).floor("h")
    key = entry.get("mppt_key")
    targets = actual.loc[actual.index < cutoff].dropna().to_dict()
    limited = {}
    if bounds is not None and not bounds.empty:
        limited = bounds.loc[bounds.index < cutoff].dropna().to_dict()
    history = {"near": {}, "ahead": {}}
    future = {"near": {}, "ahead": {}}
    errors = {"near": {}, "ahead": {}}
    for row in sorted(log, key=lambda e: e["issue_utc"]):
        if not row.get("baseline_kw"):
            continue  # stale weather, fallback, snow or pre-candidate logs
        for group, t, i in _groups(row):
            if t in targets or t in limited:
                bound = t not in targets
                y = limited[t] if bound else targets[t]
                history[group][t] = dict(
                    _row(row, i, key),
                    target=y,
                    bound=bound,
                    trial=_value(row.get("v3_limited_kw"), i),
                    previous=_value(row.get("v3_reference_kw"), i),
                    used=_value(row.get("v3_kw", row.get("pv_p50_used")), i),
                )
                if not bound and row.get("ecmwf_kw") and cutoff - t <= 45 * DAY:
                    forecasts = [
                        _value(row.get(k), i) for k in ("v3_kw", "ecmwf_kw", "pv_p50_used")
                    ]
                    if all(map(isfinite, forecasts)):
                        errors[group][t] = [abs(v - y) for v in forecasts]
    for group, t, i in _groups(entry):
        future[group][t] = dict(_row(entry, i, key), slot=i)
    hours = pd.DatetimeIndex(sorted(set().union(*history.values(), *future.values())))
    values = list(reference)
    paired = [None] * len(values)
    report = {}
    if hours.empty:
        return values, paired, report
    position = pvlib.location.Location(site["latitude"], site["longitude"]).get_solarposition(
        hours + pd.Timedelta(minutes=30)
    )
    sun = pd.DataFrame(
        {"elevation": position.apparent_elevation.values, "azimuth": position.azimuth.values},
        index=hours,
    )
    for group, rows in history.items():
        past = pd.DataFrame.from_dict(rows, orient="index").reindex(
            columns=[*CORE[:3], *OPTIONAL, "target", "bound", "trial", "previous", "used"]
        )
        if rows:
            past = past.join(sun).dropna(subset=CORE)
        exact = past.loc[past.bound.eq(False)]
        matched = exact.dropna(subset=["previous", "used"])
        info = report[group] = {
            "hours": len(exact),
            "days": exact.index.normalize().nunique() if len(exact) else 0,
            "compared": len(matched),
            "active": 0,
            "inputs": [],
        }
        if len(past) > len(exact):
            info["limited"] = len(past) - len(exact)
            checks = past.dropna(subset=["used", "trial"])
            precise = checks.loc[~checks.bound]
            limited_checks = checks.loc[checks.bound]
            trial = info["trial"] = {"hours": len(precise), "limited": len(limited_checks)}
            for key, prefix in (("trial", ""), ("used", "base_")):
                gap = limited_checks.target - limited_checks[key]
                trial[prefix + "shortfall_kwh"] = round(float(gap.clip(lower=0).sum()), 3)
                if len(precise):
                    trial[prefix + "mae_w"] = round(
                        1000 * (precise.target - precise[key]).abs().mean()
                    )
        if "ecmwf_kw" in entry:
            info["hybrid"] = _comparison(errors[group])
        if len(matched):
            for name in ("previous", "used"):
                info[name] = round(1000 * (matched[name] - matched.target).abs().mean())
        if not ready(exact) or not future[group]:
            continue
        remaining = (
            pd.DataFrame.from_dict(future[group], orient="index").join(sun).dropna(subset=CORE)
        )
        # Prefer the richest supported subset. A partial feed only affects its own hours.
        for count in range(len(OPTIONAL), -1, -1):
            for subset in combinations(OPTIONAL, count):
                if remaining.empty:
                    break
                inputs = ["P50", *subset, "physical"]
                day = remaining.dropna(subset=inputs)
                train = past.dropna(subset=inputs)
                if day.empty or not ready(train.loc[~train.bound]):
                    continue
                # A lower bound proves a miss but not its size. Keep this fit
                # in shadow until it proves itself on later exact readings.
                prediction = predict(train.loc[~train.bound], day, inputs, cutoff)
                if train.bound.any():
                    trial_values = predict(train, day, inputs, cutoff)
                    for i, kw in zip(day.slot, trial_values, strict=True):
                        if isfinite(kw):
                            info.setdefault("trial_kw", {})[i] = float(
                                np.clip(kw, lower[i], upper[i])
                            )
                for i, kw in zip(day.slot, prediction, strict=True):
                    if isfinite(kw):
                        values[i] = float(np.clip(kw, lower[i], upper[i]))
                        paired[i] = reference[i]
                        info["active"] += 1
                info["inputs"] = sorted(set(info["inputs"]).union(subset))
                remaining = remaining.drop(day.index)
    return values, paired, report


def _comparison(samples):
    """Laboratory inverse-square MAE weights, with equal shares during warm-up."""
    info = {"active": 0, "compared": len(samples), "weight": 0.5}
    if samples:
        base, source, used = np.mean(list(samples.values()), axis=0)
        info.update(v3=round(base * 1000), used=round(used * 1000))
        if len(samples) >= 30 and len({t.date() for t in samples}) >= 7:
            info["weight"] = float((base + 0.05) ** 2 / ((base + 0.05) ** 2 + (source + 0.05) ** 2))
    return info


def blend_ecmwf(entry, v3, paired, lower, upper, report):
    """Keep the unblended forecast for like-for-like scoring on closed hours."""
    result = list(v3)
    pure = [None] * len(v3)
    for group, _, i in _groups(entry):
        if paired[i] is None:
            continue
        pure[i] = v3[i]
        value = _value(entry["ecmwf_kw"], i)
        if isfinite(value):
            info = report[group]["hybrid"]
            result[i] = float(np.clip(v3[i] + info["weight"] * (value - v3[i]), lower[i], upper[i]))
            info["active"] += 1
    return result, pure


def blend_cold(entry, plan, paired, lower, upper, report):
    """Equal shares of the base model and ECMWF until V3 has learned the site.

    V3 needs three weeks of one configuration. In walk-forward tests this
    average beat the base model alone on every period. Only advance hours the
    base model still owns: the near ones already follow the latest measurements.
    """
    result = list(plan)
    for group, _, i in _groups(entry):
        value = _value(entry["ecmwf_kw"], i)
        if group != "ahead" or paired[i] is not None or not isfinite(value):
            continue
        if plan[i] != entry["baseline_kw"][i]:
            continue  # a promoted candidate already proved itself here
        result[i] = float(np.clip((plan[i] + value) / 2, lower[i], upper[i]))
        report[group]["cold"] = report[group].get("cold", 0) + 1
    return result


def calibrate_upper(log, entry, actual, upper, ceiling):
    return _calibrate_tail(log, entry, actual, upper, ceiling, "p90", 1)


def calibrate_lower(log, entry, actual, lower):
    return _calibrate_tail(log, entry, actual, lower, None, "p10", -1)


def _calibrate_tail(log, entry, actual, values, ceiling, key, sign):
    """Validate outward shifts on held-out days using the corresponding quantile loss."""
    cutoff = pd.Timestamp(entry["issue_utc"]).floor("h")
    since = cutoff - 28 * DAY
    targets = actual.loc[(actual.index >= since) & (actual.index < cutoff)].dropna().to_dict()
    pairs = {}
    for row in sorted(log, key=lambda e: e["issue_utc"]):
        if (
            not row.get("baseline_kw")
            or row.get("pv_scope") != entry.get("pv_scope")
            or pd.Timestamp(row["issue_utc"]) < since - DAY
        ):
            continue
        for group, t, i in _groups(row):
            if group != "ahead" or t not in targets:
                continue
            issued = _value(row.get(f"pv_{key}_used"), i)
            raw = _value(row.get(f"pv_{key}_before_calibration", row.get(f"pv_{key}_used")), i)
            limit = _value(row.get("pv_ceiling_kw"), i)
            if isfinite(raw) and isfinite(issued):
                pairs[t] = (
                    sign * (targets[t] - raw),
                    sign * (targets[t] - issued) > 0,
                    raw if sign < 0 else (max(0, limit - raw) if isfinite(limit) else np.inf),
                )
    days = sorted({t.date() for t in pairs})
    result = list(values)
    info = {
        "hours": len(pairs),
        "days": len(days),
        "active": 0,
        "exceeded": sum(int(v[1]) for v in pairs.values()),
        "before": sum(int(v[0] > 0) for v in pairs.values()),
    }
    holdout = 7 if sign < 0 else 3
    if len(days) < 7 + holdout:
        return result, info
    train = [v[0] for t, v in pairs.items() if t.date() < days[-holdout]]
    check = [v for t, v in pairs.items() if t.date() >= days[-holdout]]
    if len(train) < 30 or len(check) < 10 or np.mean(np.asarray(train) > 0) <= 0.20:
        return result, info
    shift = float(np.quantile(train, 0.9))
    errors, _, room = np.asarray(check).T

    def loss(delta):
        return np.mean(np.maximum(0.9 * delta, -0.1 * delta))

    info["validated"] = bool(loss(errors - np.minimum(shift, room)) < loss(errors))
    if sign < 0 and info["validated"]:
        # A short spell of low PV must not systematically increase night charging.
        wins = 0
        for day in days[-holdout:]:
            err, _, room = np.asarray([v for t, v in pairs.items() if t.date() == day]).T
            wins += int(loss(err - np.minimum(shift, room)) < loss(err))
        recent, _, room = np.asarray([v for t, v in pairs.items() if t.date() >= days[-3]]).T
        info["validated"] = wins > holdout // 2 and bool(
            loss(recent - np.minimum(shift, room)) < loss(recent)
        )
    if not info["validated"]:
        return result, info
    for group, _, i in _groups(entry):
        room = values[i] if sign < 0 else ceiling[i] - values[i]
        if group == "ahead" and room > 0:
            result[i] = float(values[i] + sign * min(room, shift))
            info["active"] += 1
    info["shift_kw"] = round(shift, 3)
    return result, info


def retain_fresh(log, entry, plan, lower, upper):
    """Reuse the fresh ensemble for the same cached weather vintage, at matching instants."""
    trace = entry.get("pv_trace") or {}
    result, info = list(plan), {"hours": 0}
    if (
        not trace.get("stale")
        or not trace.get("weather_name")
        or not entry.get("pv_scope")
        or trace.get("snow_confirmed")
        or trace.get("method") == "fallback"
    ):
        return result, info
    issue = pd.Timestamp(entry["issue_utc"])
    for row in reversed(log):
        source = row.get("pv_trace") or {}
        age = issue - pd.Timestamp(row["issue_utc"])
        if (
            not pd.Timedelta(0) < age <= pd.Timedelta(hours=6)
            or row.get("pv_scope") != entry["pv_scope"]
            or source.get("stale") is not False
            or source.get("weather_name") != trace["weather_name"]
            or source.get("provider") != trace.get("provider")
            or source.get("version") != trace.get("version")
            or row.get("pv_available") is False
            or not row.get("baseline_kw")
        ):
            continue
        past = {t: _value(row.get("pv_p50_used"), i) for g, t, i in _groups(row) if g == "ahead"}
        for i, stamp in enumerate(entry["starts_utc"]):
            value = past.get(pd.Timestamp(stamp), np.nan)
            if trace.get("nowcast") and pd.Timestamp(stamp) <= issue + NEAR:
                continue
            if isfinite(value) and upper[i] > 0:
                result[i] = float(np.clip(value, lower[i], upper[i]))
                info["hours"] += 1
        info["issue_utc"] = row["issue_utc"]
        break
    return result, info
