"""Out-of-sample selection of forecast models and PV blends."""

from collections import defaultdict
from math import isfinite

import numpy as np
import pandas as pd

from emhass.pv_quantiles import PvQuantileBundle

WEATHER_FEATURES = (
    "direct_normal_irradiance",
    "diffuse_radiation",
    "cloud_cover_low",
    "cloud_cover_mid",
    "cloud_cover_high",
)


class WeatherBundle(PvQuantileBundle):
    def _features(self, frame):
        if not self.boosters and "sun_fraction" not in self.features:
            self.features += ("sun_fraction",) + tuple(
                k for k in WEATHER_FEATURES if k in frame and frame[k].notna().any()
            )
        return super()._features(frame)


def winner(errors):
    """Matched hours, at least one week, 5% improvement and a majority of days."""
    clean = errors.dropna().abs()
    days = clean.groupby(clean.index.normalize()).mean()
    if len(days) < 7 or len(clean) < 24:
        return "base"
    scores = clean.mean()
    best = scores.idxmin()
    if scores[best] < 0.95 * scores["base"] and (days[best] < days["base"]).mean() > 0.5:
        return best
    return "base"


def select(log, actual, issue, tz, mppt_key=None):
    """Compare the last available forecast per target at comparable leads."""
    groups = {"near": {}, "ahead": {}}
    cutoff = pd.Timestamp(issue).floor("h")
    since = cutoff - pd.Timedelta(days=14)
    for row in sorted(log, key=lambda e: e["issue_utc"]):
        issued = pd.Timestamp(row["issue_utc"])
        if issued >= cutoff or not row.get("baseline_kw"):
            continue
        for i, stamp in enumerate(row["starts_utc"]):
            t = pd.Timestamp(stamp)
            if not (since <= t < cutoff and issued < t and t in actual):
                continue
            if t - issued > pd.Timedelta(hours=24):
                continue
            group = "near" if t - issued <= pd.Timedelta(hours=4) else "ahead"
            groups[group][t] = {
                k: row[col][i] - actual[t]
                for k, col in (
                    ("base", "baseline_kw"),
                    ("mix", "shadow_mix"),
                    ("adaptive", "shadow_nowcast"),
                )
            }
            curve = row.get("shadow_mppt")
            if mppt_key and row.get("mppt_key") == mppt_key and curve and i < len(curve):
                groups[group][t]["mppt"] = curve[i] - actual[t]
    result = {}
    for group, rows in groups.items():
        frame = pd.DataFrame.from_dict(rows, orient="index")
        if len(frame):
            frame.index = frame.index.tz_convert(tz)
        # Incomplete MPPT history must not shorten the other candidates' window.
        original = frame.drop(columns="mppt", errors="ignore").dropna()
        pick = winner(original) if len(original) else "base"
        result[group] = {"model": pick, "hours": len(original)}
        if mppt_key:
            matched = frame.dropna() if "mppt" in frame else pd.DataFrame()
            result[group]["mppt_hours"] = len(matched)
            if len(matched) and winner(matched) == "mppt":
                result[group].update(model="mppt", hours=len(matched))
    return result


def choose(entry, decisions, lower, upper):
    curves = {
        "base": entry["baseline_kw"],
        "mix": entry["shadow_mix"],
        "adaptive": entry["shadow_nowcast"],
    }
    if entry.get("shadow_mppt"):
        curves["mppt"] = entry["shadow_mppt"]
    values = list(curves["base"])
    for i, t in enumerate(entry["starts_utc"]):
        lead = pd.Timestamp(t) - pd.Timestamp(entry["issue_utc"])
        if not pd.Timedelta(0) < lead <= pd.Timedelta(hours=24):
            continue
        group = "near" if lead <= pd.Timedelta(hours=4) else "ahead"
        key = decisions[group]["model"]
        if key != "base" and key in curves:
            values[i] = float(np.clip(curves[key][i], lower[i], upper[i]))
    return values


def sources(entry):
    values = dict(entry.get("weather_p50") or {})
    if not values:
        values["model"] = entry["pv"]["p50"]
    if entry.get("solcast"):
        values["solcast"] = entry["solcast"]["p50"]
    if entry.get("physical_kw"):
        values["physical"] = entry["physical_kw"]
    return values


def bucket(entry, i):
    cloud = (entry.get("cloud_pct") or [])[i] if entry.get("cloud_pct") else None
    lead = pd.Timestamp(entry["starts_utc"][i]) - pd.Timestamp(entry["issue_utc"])
    return (None if cloud is None else int(cloud >= 75), lead < pd.Timedelta(hours=5))


def weights(log, actual, issue):
    """One error per target, source and regime. Only closed, previously forecast hours."""
    errors = defaultdict(dict)
    cutoff = pd.Timestamp(issue).floor("h")
    for entry in sorted(log, key=lambda e: e["issue_utc"]):
        issued = pd.Timestamp(entry["issue_utc"])
        if not cutoff - pd.Timedelta(days=16) <= issued < cutoff:
            continue
        curves = sources(entry)
        for i, stamp in enumerate(entry["starts_utc"]):
            start = pd.Timestamp(stamp)
            if not issued < start < cutoff or start not in actual:
                continue
            y = actual[start]
            if not isfinite(y):
                continue
            group = bucket(entry, i)
            for name, curve in curves.items():
                if i < len(curve) and curve[i] is not None and isfinite(curve[i]):
                    errors[group, name][start] = abs(curve[i] - y)
    # Six pseudo-observations at 1 kW keep tiny samples close to equal weighting.
    return {key: (len(v) + 6) / (sum(v.values()) + 6) for key, v in errors.items()}


def score_simple(log, actual, issue):
    """The plain average against the issued forecast on the same closed hours, 5-24 h ahead."""
    cutoff = pd.Timestamp(issue).floor("h")
    since = cutoff - pd.Timedelta(days=28)
    errors = {}
    for row in sorted(log, key=lambda e: e["issue_utc"]):
        if not row.get("simple_kw") or not row.get("pv_p50_used"):
            continue
        issued = pd.Timestamp(row["issue_utc"])
        for stamp, simple, used in zip(row["starts_utc"], row["simple_kw"], row["pv_p50_used"]):
            t = pd.Timestamp(stamp)
            if (
                simple is None
                or not since <= t < cutoff
                or not pd.Timedelta(hours=4) < t - issued <= pd.Timedelta(hours=24)
                or t not in actual
                or not isfinite(actual[t])
            ):
                continue
            errors[t] = abs(simple - actual[t]), abs(used - actual[t])
    info = {"hours": len(errors), "days": len({t.date() for t in errors})}
    if errors:
        simple, used = np.mean(list(errors.values()), axis=0)
        info.update(mae_w=round(1000 * simple), used_mae_w=round(1000 * used))
    return info


def recent_mix(log, actual, issue):
    cutoff = pd.Timestamp(issue).floor("h")
    pairs = {}
    for e in sorted(log, key=lambda e: e["issue_utc"]):
        if not e.get("shadow_mix") or pd.Timestamp(e["issue_utc"]) >= cutoff:
            continue
        for t, v in zip(e["starts_utc"], e["shadow_mix"], strict=True):
            stamp = pd.Timestamp(t)
            if (
                cutoff - pd.Timedelta(hours=2) <= stamp < cutoff
                and pd.Timestamp(e["issue_utc"]) < stamp
                and stamp in actual
                and isfinite(actual[stamp])
            ):
                pairs[stamp] = v
    if not pairs:
        return None
    return {
        "forecast_kwh": sum(pairs.values()),
        "actual_kwh": sum(actual[t] for t in pairs),
        "hours_utc": list(pairs),
    }


def predict(entry, scores, recent, ceiling):
    curves = sources(entry)
    mixed = []
    for i, cap in enumerate(ceiling):
        group = bucket(entry, i)
        pairs = [
            (v[i], scores.get((group, k), 1))
            for k, v in curves.items()
            if i < len(v) and v[i] is not None and isfinite(v[i])
        ]
        value = sum(x * w for x, w in pairs) / sum(w for _, w in pairs) if pairs else 0
        mixed.append(min(cap, max(0, value)))
    corrected = np.array(mixed, dtype=float)
    if recent and recent["forecast_kwh"] >= 0.2:
        ratio = recent["actual_kwh"] / recent["forecast_kwh"]
        # One bright hour is weak evidence. Fade over four hours from issue.
        strength = min(1, len(recent["hours_utc"]) / 2) * min(1, recent["forecast_kwh"])
        lead = (
            pd.to_datetime(entry["starts_utc"], utc=True) - pd.Timestamp(entry["issue_utc"])
        ).total_seconds()
        corrected *= 1 + strength * (np.clip(ratio, 0.3, 2.5) - 1) * np.clip(1 - lead / 14400, 0, 1)
    return mixed, np.minimum(corrected, ceiling).tolist()


def summary(entry, plan, stale, offset=0):
    totals = {}
    for key, curve in sources(entry).items():
        day = curve[offset : offset + 24]
        if len(day) == 24 and all(v is not None and isfinite(v) for v in day):
            totals[key] = round(sum(day), 2)
    values = list(totals.values())
    spread = (max(values) - min(values)) / max(1, np.mean(values)) if values else 0
    level = (
        "unknown"
        if stale or len(values) < 2
        else "low"
        if spread > 0.5
        else "medium"
        if spread > 0.2
        else "high"
    )
    return {
        "sources": totals,
        "agreement": level,
        "stale": stale,
        "plan": round(sum(plan[offset : offset + 24]), 2),
    }
