"""Replay two equal MPPTs on the weekly evaluation grid exported by shade_forecast."""

import argparse
import json
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
from shade_forecast import DAY, load_site, pipeline, retrain, weather_history


def measurements(stats, ids, total):
    if len(ids) != 2 or len(set(ids)) != 2 or not all(stats.get(k) for k in ids):
        raise ValueError("Two separate MPPT power histories are required")
    power = (
        pd.DataFrame(
            {
                f"pv{i}": {pipeline._stat_hour(r["start"]): r.get("mean") for r in stats[key]}
                for i, key in enumerate(ids, 1)
            },
            index=total.index,
            dtype=float,
        )
        / 1000
    )
    matches = (power.sum(axis=1) - total).abs() <= 0.1 + 0.1 * total
    return power.where(matches & power.ge(0).all(axis=1))


def clean_pair(power):
    # Called AFTER slicing at the training cutoff so the next reading cannot leak.
    adjacent = power.index.to_series().diff() == pd.Timedelta(hours=1)
    repeat = (power.eq(power.shift()) & power.gt(0)).any(axis=1) & adjacent
    return power.mask(repeat | repeat.shift(-1, fill_value=False))


def forecast(key, site, audit, power, weather, cutoffs):
    # Keep the station's SOC, load, export and clipping flags for both strings.
    params = dict(site, extra_pv_arrays=[])
    if key == "control":
        params["panel_kwp"] *= 2
    predictions = []
    with tempfile.TemporaryDirectory(prefix="mppt-lab-") as tmp:
        folder = Path(tmp) / "model"
        for cutoff, group in cutoffs.groupby(cutoffs):
            train = audit.loc[audit.index < cutoff].copy()
            pair = clean_pair(power.loc[train.index])
            target = train.pv_measured_kw if key == "control" else pair[key]
            train["pv_measured_kw"] = target.where(pair.notna().all(axis=1))
            retrain._fit_pv(folder, train, params, weather.loc[weather.index <= cutoff])
            model = pipeline.PvQuantileBundle.load(folder)
            frame = pipeline.pv_weather_frame(
                model.geometry, weather, group.index, "_previous_day1"
            )
            pred = model.predict(frame).pv_p50_kw
            predictions.append(pd.Series(pred.to_numpy(), index=group.index, name=key))
    return pd.concat(predictions)


def replay(archive, statistics, ids, baseline):
    site, audit = load_site(archive, ids)
    audit = audit[~audit.index.duplicated(keep="last")]
    weather = weather_history(archive, site)
    power = measurements(json.loads(Path(statistics).read_text()), ids, audit.pv_measured_kw)
    rows = pd.read_csv(baseline, index_col="start_utc", parse_dates=["start_utc"])
    cutoffs = pd.to_datetime(rows.cutoff, utc=True)
    if (
        not rows.index.is_unique
        or not (rows.index - cutoffs).between(DAY, 8 * DAY, inclusive="left").all()
        or not np.allclose(rows.actual, audit.pv_measured_kw.reindex(rows.index))
    ):
        raise ValueError("Baseline must match the station and use the day-ahead cutoff")
    with ProcessPoolExecutor(max_workers=3) as pool:
        jobs = [
            pool.submit(forecast, k, site, audit, power, weather, cutoffs)
            for k in ("pv1", "pv2", "control")
        ]
        for job in jobs:
            series = job.result()
            rows[series.name] = series
    rows["split"] = rows.pv1 + rows.pv2
    if not np.isfinite(rows[["base", "control", "pv1", "pv2", "actual"]]).all().all():
        raise ValueError("Incomplete forecast coverage")
    return rows.join(clean_pair(power).add_suffix("_actual"))


def comparison(rows):
    """Matched MAE in watts; observed MPPT deficit is for scoring only."""
    errors = rows[["base", "control", "split"]].sub(rows.actual, axis=0).abs() * 1000
    groups = {
        "daylight": rows,
        "morning": rows[rows.hour.between(6, 10)],
        "mapped": rows[rows.factor > 0],
        "mapped_deficit": rows[(rows.factor > 0) & rows.pv1_deficit_observed],
        **dict(list(rows.groupby(rows.date.astype(str).str[:7]))),
    }
    result = {}
    for name, group in groups.items():
        if group.empty:
            continue
        mae = errors.loc[group.index].mean()
        result[name] = {
            "hours": len(group),
            **mae.to_dict(),
            "change_pct": 100 * (mae.split / mae.base - 1) if mae.base else np.nan,
        }
    return pd.DataFrame.from_dict(result, orient="index")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive")
    parser.add_argument("statistics")
    parser.add_argument("baseline", help="CSV from shade_forecast.py --csv")
    parser.add_argument("--equal-split", nargs=2, required=True)
    parser.add_argument("--csv", required=True)
    args = parser.parse_args()
    result = replay(args.archive, args.statistics, args.equal_split, args.baseline)
    result.to_csv(args.csv)
    print(comparison(result).round(2))
