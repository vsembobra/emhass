"""Day-ahead V4 experiment. No live model, HA or inverter writes."""

import argparse
import gzip
import json
import sqlite3
import zipfile
from pathlib import Path

import ensemble_lab as lab
import numpy as np
import pandas as pd
from shade_lab import shading

DAY = pd.Timedelta(days=1)


def adjust(past, day):
    """Trust the V3 residual only where it helped on earlier matched hours."""
    weights = np.ones(len(day))
    shadows = np.zeros(len(day))
    if not past.empty:
        # Partial pooling: 12 hours of prior confidence in the full correction.
        err = past.target - past.P50
        correction = past.V3 - past.P50
        gap = correction.abs()
        advantage = err.abs() - (err - correction).abs()
        for group in range(3):
            local = past.regime == group
            if local.sum() < 12:
                continue
            # Fit a bounded least squares slope per cloud regime, with a ridge
            # prior at one. Penalize recent losses in absolute error separately.
            x = correction[local]
            slope = (x @ err[local] + 12) / (x @ x + 12)
            recent = local & (past.index >= day.index[0] - 14 * DAY)
            loss = max(0, -advantage[recent].sum()) / (gap[recent].sum() + 1)
            weights[day.regime == group] = np.clip(slope, 0, 1) * (1 - loss)
        if "loss" in past:
            # Equal strings only. Never subtract more than the historically
            # observed overestimate for the same sun position.
            for cell in shading.cells(past[["az", "el", "date", "hour", "loss"]].dropna()):
                if not cell["suspect"]:
                    continue
                here = (day.az == cell["az"]) & (day.el == cell["el"])
                seen = past[(past.az == cell["az"]) & (past.el == cell["el"])]
                bias = max(0, (seen.V3 - seen.target).median())
                shadows[here] = np.minimum(bias, day.P50[here] * cell["deficit"] / 200)
    prediction = day.P50 + weights * (day.V3 - day.P50) - shadows
    return day.assign(V4=prediction.clip(day.low, day.high), trust=weights, shade_kw=shadows)


def replay(curves, site, pair=None):
    d = curves.copy()
    d["regime"] = np.digitize(d.cloud, [30, 75])
    d["az"] = (d.azimuth // 15 * 15).astype(int)
    d["el"] = (d.elevation // 10 * 10).astype(int)
    d["hour"] = d.index.tz_convert(site["time_zone"]).hour
    d["target"] = d.target.where(d.elevation > 10)
    if pair is not None:
        # Only the first site has two known equal strings and a PV1 morning shadow.
        valid = (pair.pv1_actual >= 0) & (pair.pv2_actual > 0.1)
        valid &= (pair.pv1_actual + pair.pv2_actual - pair.actual).abs() <= 0.1 + 0.1 * pair.actual
        d["loss"] = (1 - pair.pv1_actual / pair.pv2_actual.where(valid)).clip(0, 1)
    d["V3"] = np.nan
    d["active"] = False
    log, results = [], []
    for _, day in d.groupby("date"):
        if len(day) != 24:
            continue
        issue = day.index[0] - pd.Timedelta(minutes=1)
        entry = {
            "issue_utc": issue.isoformat(),
            "starts_utc": [t.isoformat() for t in day.index],
            "baseline_kw": day.P50.tolist(),
            "pv": {"p50": day.P50.tolist()},
            "physical_kw": day.physical.tolist(),
            "weather_kw": day.weather.tolist(),
            "cloud_pct": day.cloud.tolist(),
        }
        if pair is not None:
            entry.update(mppt_key="pair", shadow_mppt=day.mppt.clip(day.low, day.high).tolist())
        log = [r for r in log if pd.Timestamp(r["issue_utc"]) >= issue - 45 * DAY]
        v3, paired, _ = lab.ensemble_v3.apply(
            log, entry, d.target, day.P50.tolist(), day.low.tolist(), day.high.tolist(), site
        )
        log.append(entry)
        past = d.loc[
            (d.index >= issue - 45 * DAY)
            & (d.index < issue.floor("h"))
            & d.active
            & d.target.notna()
        ]
        d.loc[day.index, "V3"] = v3
        d.loc[day.index, "active"] = pd.notna(paired)
        current = d.loc[day.index]
        out = adjust(past, current)
        out.loc[~out.active, "V4"] = out.V3
        results.append(out)
    return pd.concat(results)


def snapshot(path, site, audit):
    with zipfile.ZipFile(path) as z:
        log = list(
            map(json.loads, gzip.decompress(z.read("data/forecast_log.jsonl.gz")).splitlines())
        )
        reports = sorted(
            k
            for k in z.namelist()
            if k.startswith("data/shadow_reports/") and k.endswith(".json.gz")
        )
        zones = json.loads(gzip.decompress(z.read(reports[-1])))["advisory"]["programs"]
        with sqlite3.connect(":memory:") as db:
            db.deserialize(z.read("data/outages.sqlite"))
            outages = [
                {"start": a, "end": b, "interrupted": i}
                for a, b, i in db.execute(
                    "SELECT start,end,interrupted FROM outage_events WHERE cancelled=0"
                )
            ]
    opts = dict(site)
    if not opts["tariff_enabled"]:
        opts.update(
            tariff_enabled=True,
            tariff_normal_price=2.0,
            tariff_cheap_price=1.0,
            tariff_cheap_windows="23:00-07:00",
        )
    part = audit.loc[
        audit.index >= pd.Timestamp(log[0]["issue_utc"]) - DAY,
        ["soc_mean", "pv_measured_kw", "load_kw", "critical_load_kw", "pv_filter"],
    ]
    return {
        "options": opts,
        "zones": zones,
        "log": log,
        "outages": outages,
        "audit": part.assign(start=part.index).to_dict("records"),
    }


def night_entries(rows, data):
    entries = []
    for _, day in rows.groupby("date"):
        chosen = lab.plan_lab.select_forecast(data["log"], day.index[0])
        if not chosen:
            continue
        times, fc, issued = chosen
        assert day.index.equals(times[:24]) and day.active.iloc[4:].all()
        entry = {
            "issue_utc": issued,
            "starts_utc": list(map(str, day.index)),
            "load_p50_used": fc["load_p50_used"][:24],
            "reserve_kwh_by_hour": fc["reserve_kwh_by_hour"][:24],
            "pv_p10_used": day.low.tolist(),
            "pv_p90_used": day.high.tolist(),
            "pv": {"p50": day.P50.tolist()},
            "physical_kw": day.physical.tolist(),
        }
        entry["outage_regime"] = next(
            r["outage_regime"] for r in data["log"] if r["issue_utc"] == issued
        )
        entry["agreement"] = lab.pv_lab.summary(entry, day.P50.to_numpy(), False)["agreement"]
        entries.append(entry)
    return entries


def nights(rows, data, mode):
    entries = night_entries(rows, data)
    records = []
    for model in ("V3", "V4"):
        for entry in entries:
            entry["pv_p50_used"] = rows.loc[
                pd.to_datetime(entry["starts_utc"], utc=True), model
            ].tolist()
        run = lab.plan_lab.run(dict(data, log=entries), scenarios=(mode,))
        for day in run["days"]:
            variant = day["variants"][mode].copy()
            records.append(
                dict(
                    date=day["date"],
                    model=model,
                    initial=run["initial"],
                    soc_07=variant.pop("trace")[6],
                    **variant,
                )
            )
    return pd.DataFrame(records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("curves", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--pair", type=Path)
    args = parser.parse_args()
    site, audit = lab.load_site(args.archive, None)
    curves = pd.read_csv(args.curves, index_col=0, parse_dates=[0])
    pair = pd.read_csv(args.pair, index_col=0, parse_dates=[0]) if args.pair else None
    rows = replay(curves, site, pair)
    args.output.mkdir(parents=True, exist_ok=True)
    rows.to_csv(args.output / "hours.csv", index_label="start_utc")
    clean = rows[rows.active & rows.target.notna()]
    print(len(clean), clean[["V3", "V4"]].sub(clean.target, axis=0).abs().mean() * 1000, flush=True)
    data = snapshot(args.archive, site, audit)
    for mode in ("balanced", "p50"):
        table = nights(rows, data, mode)
        table.to_csv(args.output / (mode + ".csv"), index=False)
        print(mode, lab.energy_summary(table, data["options"]).to_string(), flush=True)
