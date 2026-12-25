"""Offline-only experiment selecting PV corrections by cloud cover."""

from math import isfinite

import numpy as np
import pandas as pd
from ensemble_v3 import DAY, _groups, _value


def _sky(cloud):
    if isfinite(cloud) and 0 <= cloud <= 100:
        return "clear" if cloud <= 30 else "variable" if cloud <= 80 else "overcast"
    return None


def _options(row, i, prior, low, high):
    base = _value(row.get("baseline_kw"), i)
    other = _value(row.get("ecmwf_kw"), i)
    return np.clip(
        [prior, base, other, (base + other) / 2, _value(row.get("physical_kw"), i)], low, high
    )


def adapt(log, entry, actual, plan, lower, upper, tz):
    """Select by sky regime on closed hours. Always score the unmodified incumbent."""
    result, info = list(plan), {"active": 0, "regimes": {}}
    issue = pd.Timestamp(entry["issue_utc"]).floor("h")
    since = issue - 28 * DAY
    targets = actual.loc[(actual.index >= since) & (actual.index < issue)].dropna().to_dict()
    pairs = {}
    for row in sorted(log, key=lambda r: r["issue_utc"], reverse=True):
        if (
            not row.get("prior_kw")
            or row.get("pv_scope") != entry.get("pv_scope")
            or pd.Timestamp(row["issue_utc"]) < since - DAY
        ):
            continue
        for group, t, i in _groups(row):
            if group != "ahead" or t not in targets or t in pairs:
                continue
            sky = _sky(_value(row.get("cloud_pct"), i))
            prior = _value(row["prior_kw"], i)
            low = _value(row.get("pv_p10_before_calibration"), i)
            high = _value(row.get("pv_p90_before_calibration"), i)
            if sky and low <= prior <= high and high > 0:
                pairs[t] = (sky, targets[t], low, high, *_options(row, i, prior, low, high))

    for regime in ("clear", "variable", "overcast"):
        rows = [
            (t.tz_convert(tz).date(), *v[1:]) for t, v in sorted(pairs.items()) if v[0] == regime
        ]
        days = sorted({r[0] for r in rows})
        detail = {"model": "prior", "hours": len(rows), "days": len(days)}
        info["regimes"][regime] = detail
        if len(days) < 14 or len(rows) < 24:
            continue
        split = days[-7]
        train = np.array([r[0] < split for r in rows])
        if train.sum() < 16 or (~train).sum() < 8:
            continue
        y, lo, hi, prior, *others = np.asarray([r[1:] for r in rows]).T
        if prior[train].sum() <= 0:
            continue
        scale = float(np.clip(y[train].sum() / prior[train].sum(), 0.7, 1.4))
        choices = np.array([prior, *others, np.clip(prior * scale, lo, hi)])
        # Learn the sign on the training split alone. A model that corrects
        # underestimation cannot also cut unrelated hours (and vice versa).
        drift = float((prior[train] - y[train]).sum())
        if drift == 0:
            continue
        choices = np.minimum(choices, prior) if drift > 0 else np.maximum(choices, prior)
        errors = choices - y
        # Require gains on both parts and check aggregate error on the validation days.
        fit = np.abs(errors[:, train]).mean(axis=1)
        check = np.abs(errors[:, ~train]).mean(axis=1)
        daily = np.array(
            [errors[:, [r[0] == d for r in rows]].sum(axis=1) for d in days if d >= split]
        )
        energy = np.abs(daily).mean(axis=0)
        # A single good day cannot earn promotion. Resist chasing a temporary
        # bias when the holdout points the other way.
        gain = np.abs(daily[:, :1]) - np.abs(daily)
        stable = gain.sum(axis=0) > gain.max(axis=0)
        bias = np.abs(daily.sum(axis=0))
        good = (fit < fit[0] * 0.95) & (check < check[0] * 0.95) & (energy < energy[0])
        good &= stable & (bias <= bias[0])
        good &= (gain > 0).sum(axis=0) >= 5
        for segment in (train, ~train):
            over = errors[:, segment].clip(min=0).sum(axis=1)
            good &= over <= over[0]
        if not good.any():
            continue
        best = int(np.argmin(np.where(good, check + fit, np.inf)))
        names = ("prior", "base", "ecmwf", "fixed", "physical", "scaled")
        detail.update(
            direction="down" if drift > 0 else "up",
            model=names[best], scale=scale, mae_kw=float(check[best]), prior_mae_kw=float(check[0])
        )
        for group, _, i in _groups(entry):
            if (
                group != "ahead"
                or _sky(_value(entry.get("cloud_pct"), i)) != regime
                or upper[i] <= 0
            ):
                continue
            candidates = _options(entry, i, plan[i], lower[i], upper[i])
            value = plan[i] * scale if best == 5 else candidates[best]
            if isfinite(value) and (value - plan[i]) * drift < 0:
                result[i] = float(np.clip(value, lower[i], upper[i]))
                info["active"] += 1
    return result, info
