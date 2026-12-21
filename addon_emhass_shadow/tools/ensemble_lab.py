"""Offline comparison of five day-ahead strategies. All hour keys are UTC."""

import argparse
import json
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import pvlib
from mppt_forecast import forecast, measurements
from shade_forecast import DAY, load_site, retrain, weather_history
from shade_forecast import pipeline as p

import plan_lab  # isort: skip
import ensemble_v3  # isort: skip
import pv_lab  # isort: skip

NAMES = ["P50", "Winner", "V1", "V2", "V3"]
INPUTS = ["P50", "mppt", "weather", "physical"]


def station(site, audit, weather, cutoffs):
    opts = dict(site, panel_kwp=2 * site["panel_kwp"], extra_pv_arrays=[])
    geo = p.site_pv_geometry(opts)
    frame = p.pv_weather_frame(geo, weather, audit.index, "_previous_day1")
    limited = p.pv_sink_limited_mask(audit, opts.get("max_charge_kw"))
    lower = audit.pv_filter.isin(["keep", "grid_quality", "possible_curtailment"]) & (
        limited | audit.pv_filter.eq("possible_curtailment")
    )
    frame["pv_measured_kw"] = audit.pv_measured_kw.where(
        (p.learning.pv_target_mask(audit) & ~limited) | lower
    ).to_numpy()
    frame.loc[frame.poa_forecast_kw.isna(), "pv_measured_kw"] = np.nan
    outputs = []
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "pv"
        for cutoff, group in cutoffs.groupby(cutoffs):
            mask = audit.index < cutoff
            retrain._fit_pv(folder, audit[mask], opts, weather.loc[:cutoff])
            model = p.PvQuantileBundle.load(folder)
            train = frame.loc[mask]
            candidate = pv_lab.WeatherBundle.fit(
                train,
                geo,
                sample_weight=retrain.recency_weights(train.index),
                lower_bound=pd.Series(lower.loc[mask].to_numpy(), index=train.index),
            )
            test = p.pv_weather_frame(geo, weather, group.index, "_previous_day1")
            curves = model.predict(test)
            curves["weather"] = candidate.predict(test).pv_p50_kw
            curves["physical"] = test.poa_forecast_kw
            curves["cloud"] = test.cloud_cover_pct
            curves["clear"] = p.clear_sky_power_kw(geo, test.index)
            sun = pvlib.location.Location(geo.latitude, geo.longitude).get_solarposition(test.index)
            curves["elevation"] = sun.apparent_elevation
            curves["azimuth"] = sun.azimuth
            curves.index = group.index
            outputs.append(curves)
    return pd.concat(outputs).rename(
        columns={"pv_p50_kw": "P50", "pv_p10_kw": "low", "pv_p90_kw": "high"}
    )


def generate(archive, stats, ids, baseline):
    site, audit = load_site(archive, ids)
    weather = weather_history(archive, site)
    power = measurements(json.loads(Path(stats).read_text()), ids, audit.pv_measured_kw)
    old = pd.read_csv(baseline, index_col="start_utc", parse_dates=["start_utc"])
    starts = pd.to_datetime(old.cutoff.unique(), utc=True)
    cutoffs = pd.concat(
        [pd.Series(t, index=pd.date_range(t + DAY, periods=168, freq="h")) for t in starts]
    )
    with ProcessPoolExecutor(max_workers=3) as pool:
        jobs = [
            pool.submit(forecast, k, site, audit, power, weather, cutoffs) for k in ("pv1", "pv2")
        ]
        results = station(site, audit, weather, cutoffs)
        results["mppt"] = jobs[0].result() + jobs[1].result()
    results = results.dropna()
    for old_key, new_key in [("base", "P50"), ("split", "mppt")]:
        np.testing.assert_allclose(results.loc[old.index, new_key], old[old_key], atol=1e-6)
    results["target"] = old.actual
    results["mapped"] = old.factor.gt(0).reindex(results.index, fill_value=False)
    return results


def recency(age):
    # Fixed prior: the four trailing windows have 15/30/35/20% of the vote.
    w = np.zeros(len(age))
    for days, share in [(3, 0.15), (14, 0.30), (60, 0.35), (365, 0.20)]:
        keep = (age > 0) & (age <= days)
        if keep.any():
            w[keep] += share / keep.sum()
    return w / w.sum()


def blend(past, day):
    if len(past) < 24 or past.index.normalize().nunique() < 7:
        return [day.P50.to_numpy()] * 3
    age = np.asarray((day.index[0] - past.index) / DAY)
    w = recency(age)
    x = day[INPUTS].to_numpy()
    y = past.target.to_numpy()
    err = np.abs(past[INPUTS].to_numpy() - y[:, None])

    def inverse(mae):
        weights = 1 / (mae + 0.05)
        return (x * weights).sum(axis=1) / weights.sum(axis=-1)

    mae = w @ err
    v1 = inverse(mae)

    def delta(col):
        return day[col].to_numpy()[:, None] - past[col].to_numpy()

    distance = (
        (delta("cloud") / 25) ** 2
        + (delta("elevation") / 15) ** 2
        + (2 * np.sin(np.deg2rad(delta("azimuth")) / 2) / 0.5) ** 2
    )
    similarity = np.exp(-0.5 * distance) * w
    # Shrink sparsely observed regimes back toward global source errors.
    v2 = inverse((similarity @ err + 0.05 * mae) / (similarity.sum(axis=1, keepdims=True) + 0.05))
    v3 = v2
    if ensemble_v3.ready(past):
        v3 = ensemble_v3.predict(past, day, INPUTS, day.index[0])
    return v1, v2, v3


def compare(curves, tz, kwp):
    actual = curves.target.where(curves.elevation > 10).dropna()
    completed = []
    log = []
    for date, day in curves.groupby(curves.index.tz_convert(tz).date):
        if len(day) != 24:
            continue
        issue = day.index[0] - pd.Timedelta(minutes=1)
        cutoff = issue.floor("h")
        hist = curves.loc[(curves.index < cutoff) & curves.target.notna() & (curves.elevation > 10)]
        log = [r for r in log if pd.Timestamp(r["issue_utc"]) >= issue - 17 * DAY]
        entry = {
            "issue_utc": issue.isoformat(),
            "starts_utc": [t.isoformat() for t in day.index],
            "baseline_kw": day.P50.tolist(),
            "pv": {"p50": day.P50.tolist()},
            "physical_kw": day.physical.tolist(),
            "cloud_pct": day.cloud.tolist(),
            "shadow_mppt": day.mppt.clip(day.low, day.high).tolist(),
            "mppt_key": "pair",
        }
        mix, adaptive = pv_lab.predict(
            entry,
            pv_lab.weights(log, actual, issue),
            pv_lab.recent_mix(log, actual, issue),
            np.minimum(kwp, 1.2 * day.clear.to_numpy()),
        )
        entry.update(shadow_mix=mix, shadow_nowcast=adaptive)
        chosen = pv_lab.select(log, actual, issue, tz, "pair")
        winner = pv_lab.choose(entry, chosen, day.low.tolist(), day.high.tolist())
        out = day.assign(Winner=winner, choice=chosen["ahead"]["model"], date=str(date))
        for k, values in zip(NAMES[2:], blend(hist, day), strict=True):
            out[k] = np.clip(values, day.low, day.high)
        completed.append(out)
        log.append(entry)
    return pd.concat(completed)


def nights(rows, snapshot, initial=None, mode="balanced", ignore_outages=False):
    """Use identical pre-midnight load and reserve plans and a 24-hour PV horizon."""
    data = json.loads(Path(snapshot).read_text())
    log = []
    for _, day in rows.groupby("date"):
        start = day.index[0]
        chosen = plan_lab.select_forecast(data["log"], start)
        if not chosen:
            continue
        times, fc, issued = chosen
        if not day.index.equals(times[:24]):
            raise ValueError("Nonmatching hours")
        entry = {
            "starts_utc": list(map(str, day.index)),
            "issue_utc": issued,
            "load_p50_used": fc["load_p50_used"][:24],
            "reserve_kwh_by_hour": fc["reserve_kwh_by_hour"][:24],
            "pv_p10_used": day.low.tolist(),
            "pv_p90_used": day.high.tolist(),
            "pv": {"p50": day.P50.tolist()},
            "physical_kw": day.physical.tolist(),
        }
        # Last known reserve and agreement are identical across all five arms.
        entry["outage_regime"] = any(v > 0 for v in entry["reserve_kwh_by_hour"])
        entry["agreement"] = pv_lab.summary(entry, day.P50.to_numpy(), False)["agreement"]
        log.append(entry)
    if not log:
        raise ValueError("No overlapping plans")
    table = []
    for name in NAMES:
        for entry in log:
            entry["pv_p50_used"] = rows.loc[
                pd.to_datetime(entry["starts_utc"], utc=True), name
            ].tolist()
        run = plan_lab.run(dict(data, log=log), initial, ignore_outages, scenarios=(mode,))
        for day in run["days"]:
            r = day["variants"][mode]
            table.append(
                dict(
                    date=day["date"],
                    model=name,
                    initial=run["initial"],
                    soc_07=r["trace"][6],
                    **{k: v for k, v in r.items() if k != "trace"},
                )
            )
    return pd.DataFrame(table)


def energy_summary(table, opts):
    by = table.groupby("model", sort=False)
    totals = by[
        ["cost", "cheap", "peak", "night_charge", "unmet", "below", "outage", "spill"]
    ].sum()
    totals["target_pct"] = by.target.mean() * 100
    totals["soc_07"] = by.soc_07.mean()
    totals["final_soc"] = by.end.last()
    totals["equivalent_cost"] = (
        totals.cost
        + (by.initial.first() - totals.final_soc)
        * opts["capacity_kwh"]
        * opts["tariff_cheap_price"]
        / opts["charge_efficiency"]
    )
    return totals


def accuracy(rows, tz):
    valid = rows.dropna(subset=["target"])
    hour = valid.index.tz_convert(tz).hour
    errors = valid[NAMES].sub(valid.target, axis=0)
    return pd.DataFrame(
        {
            "mae": errors.abs().mean(),
            "rmse": errors.pow(2).mean().pow(0.5),
            "bias": errors.mean(),
            "morning": errors.loc[(hour >= 6) & (hour < 11)].abs().mean(),
            "mapped": errors.loc[valid.mapped].abs().mean(),
        }
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive")
    parser.add_argument("statistics")
    parser.add_argument("baseline", help="mppt_forecast.py CSV")
    parser.add_argument("snapshot", help="plan_lab.py history JSON")
    parser.add_argument("output", type=Path)
    parser.add_argument("--equal-split", nargs=2, required=True)
    args = parser.parse_args()
    opts = json.loads(Path(args.snapshot).read_text())["options"]
    site, _ = load_site(args.archive, args.equal_split)
    if site["time_zone"] != opts["time_zone"]:
        raise ValueError("Snapshot time zone mismatch")
    features = generate(args.archive, args.statistics, args.equal_split, args.baseline)
    rows = compare(features, opts["time_zone"], 2 * site["panel_kwp"])
    args.output.mkdir(exist_ok=True, parents=True)
    rows.to_csv(args.output / "ensemble-hours.csv", index_label="start_utc")
    print(accuracy(rows, opts["time_zone"]))
    for label, mode, initial, up in [
        ("main", "balanced", None, False),
        ("median", "p50", None, False),
        ("grid", "balanced", None, True),
        ("low", "balanced", 0.45, False),
        ("high", "balanced", 0.85, False),
    ]:
        results = nights(rows, args.snapshot, initial, mode, up)
        results.to_csv(args.output / f"ensemble-{label}.csv", index=False)
        print(label, energy_summary(results, opts))
