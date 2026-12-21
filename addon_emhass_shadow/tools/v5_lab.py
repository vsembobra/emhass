"""Offline V5 replay on weather_ensemble_lab hours.csv. No production imports."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

MODELS = ["V3", "V3_ECMWF", "V5"]
DAY = pd.Timedelta(days=1)


def contextual(rows):
    """Pool sparse cloud/time cells toward their marginal and global errors."""
    sources = ["V3", "ecmwf"]
    errors = rows[sources].sub(rows.target, axis=0).dropna()
    # Forecast cloud, not observed weather. Hours are site-local.
    clouds = np.digitize(rows.cloud, [30, 75])
    periods = np.digitize(rows.hour, [11, 15])
    cells = pd.Series(3 * clouds + periods, index=rows.index)
    weights = pd.Series(0.5, index=rows.index)
    for _, day in rows.groupby("date"):
        t = day.index[0]
        past = errors.loc[
            (errors.index >= t - 45 * DAY) & (errors.index < t - pd.Timedelta(hours=1))
        ]
        if len(past) < 30 or past.index.normalize().nunique() < 7:
            continue
        x = past.to_numpy()
        tags = cells.loc[past.index].to_numpy()
        for tag in cells.loc[day.index].unique():
            # Same cloud AND period receive full weight. Either alone gets
            # partial credit. A global prior keeps rare cells stable.
            local = ((tags // 3 == tag // 3).astype(float) + (tags % 3 == tag % 3)) / 2
            w = local**2 + 30 / len(x)
            w /= w.sum()
            # Persistent signed errors increase the penalty for that source.
            risk = w @ np.abs(x) + 0.5 * np.abs(w @ x)
            trust = (0.05 + risk) ** -2
            weights.loc[day.index[cells.loc[day.index] == tag]] = trust[0] / trust.sum()
    return weights


def noon(rows):
    """Fit persistence of the morning miss separately for each model and future hour."""
    # Leave 11:00–12:00 out of the signal since frozen-reading checks use the next row.
    early = (rows.hour < 11) & rows.active & rows.target.notna() & (rows.clear > 0.1)
    morning = rows.loc[early]
    residual = morning[MODELS].rsub(morning.target, axis=0)
    by_date = morning.groupby("date")
    signal = residual.groupby(morning.date).sum().div(by_date.clear.sum(), axis=0)
    signal = signal.loc[by_date.size() >= 2].clip(-1, 1)
    out = rows[MODELS].copy()
    for _, group in rows[rows.hour >= 12].groupby("hour"):
        x = signal.reindex(group.date).set_axis(group.index)
        y = (
            group[MODELS]
            .rsub(group.target, axis=0)
            .div(group.clear.where(group.clear > 0.1), axis=0)
        )
        # Only earlier days, shrink toward no correction. Retain daylight only.
        valid = y.notna() & x.notna()

        def trailing(frame):
            return frame.rolling("90D", closed="left", min_periods=10).sum()

        beta = trailing(x * y.clip(-1, 1)) / (trailing(x.where(valid) ** 2) + 0.5)
        change = (beta.clip(0, 1) * x).fillna(0).mul(group.clear, axis=0)
        estimate = group[MODELS] + change
        capped = estimate.clip(lower=0, upper=1.2 * group.clear, axis=0)
        out.loc[group.index] = capped.where(change.ne(0), group[MODELS])
    return out.add_suffix("_noon")


def replay(rows):
    rows = rows.sort_index().copy()
    rows["weight_v3"] = contextual(rows)
    rows["V5"] = rows.weight_v3 * rows.V3 + (1 - rows.weight_v3) * rows.ecmwf
    return rows.join(noon(rows))


def report(rows, folder):
    # Retain the exact matched sample of the previous weather experiment.
    matched = rows.active & rows.target.notna() & rows.WE.notna()
    complete = rows.valid & (rows.active | (rows.hour < 4)) & rows.WE.notna()
    count = rows[complete].groupby("date").size()
    full = rows[rows.date.isin(count[count == 24].index)]
    daily = full.groupby("date")[["actual", *MODELS]].sum()
    updated = [m + "_noon" for m in MODELS]
    remaining = full[full.hour >= 12].groupby("date")[["actual", *MODELS, *updated]].sum()
    diff = daily[MODELS].sub(daily.actual, axis=0).abs()
    hourly = rows.loc[matched, MODELS].sub(rows.loc[matched, "target"], axis=0).abs()
    afternoon = remaining[MODELS + updated].sub(remaining.actual, axis=0).abs().mean()
    metrics = pd.DataFrame(
        {
            "mae_w": hourly.mean() * 1000,
            "mae_kwh": diff.mean(),
            "median_kwh": diff.median(),
            "p90_kwh": diff.quantile(0.9),
            "over_10": (diff > 10).sum(),
            "after_12_original": afternoon[MODELS],
            "after_12_updated": afternoon[updated].values,
        }
    )
    folder.mkdir(parents=True, exist_ok=True)
    daily.to_csv(folder / "days.csv")
    remaining.to_csv(folder / "remaining.csv")
    rows[["date", "hour", "cloud", "weight_v3", "actual", "target", *MODELS, *updated]].assign(
        matched=matched
    ).to_csv(folder / "hours.csv", index_label="start_utc")
    metrics.to_csv(folder / "summary.csv")
    print(folder, len(hourly), len(daily), metrics.round(4).to_string(), sep="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("hours", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report(replay(pd.read_csv(args.hours, index_col=0, parse_dates=[0])), args.output)
