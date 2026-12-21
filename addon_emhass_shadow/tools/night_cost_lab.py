"""Offline V3 night-charge comparison using past day-ahead PV errors only."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
import v4_lab

lab = v4_lab.lab
plan = lab.plan_lab
WEIGHTS = (0, 0.25, 0.5, 0.75, 1)


def daily_errors(rows):
    """One signed error per day, scaled by the corresponding forecast spread."""
    usable = rows[rows.active & (rows.elevation > 10)]
    good = usable.dropna(subset=["target"])
    totals = good.groupby("date")[["low", "V3", "high", "target"]].sum()
    delta = totals.target - totals.V3
    spread = (totals.high - totals.V3).where(delta >= 0, totals.V3 - totals.low)
    coverage = good.groupby("date").size() / usable.groupby("date").size()
    errors = (delta / spread.clip(lower=0.5)).where(coverage >= 0.75).dropna()
    errors.index = rows.groupby("date").apply(lambda g: g.index[-1] + plan.HOUR).loc[errors.index]
    return errors


def samples(errors, start, fc):
    # Rescale the previous 45 days' weather misses to tomorrow's uncertainty.
    history = errors[(errors.index <= start) & (errors.index > start - 45 * v4_lab.DAY)]
    mid = np.asarray(fc["pv_p50_used"])
    low = np.asarray(fc["pv_p10_used"])
    high = np.asarray(fc["pv_p90_used"])
    error = history.to_numpy()[:, None]
    return np.clip(mid + error * np.where(error < 0, mid - low, high - mid), 0, high)


def cost(battery, initial, settings, times, prices, load, solar, cheap):
    # Grid available during scoring. Real outages are visible only to the replay.
    soc = initial
    bill = 0
    for i, (stamp, price, demand, pv) in enumerate(zip(times, prices, load, solar, strict=True)):
        step = plan.ReplayStep(stamp.to_pydatetime(), 1, pv, demand, demand, True, price)
        action = plan.dispatch(battery, soc, *settings[i], 1, pv - demand)
        result = plan.simulate([step], battery, soc, lambda _, __, a=action: a)
        soc = result.final_soc
        bill += result.net_cost
    # Credit usable remaining charge. Spilled PV is already reflected in the bill.
    return bill + (initial - soc) * battery.capacity_kwh * cheap / battery.charge_efficiency


def compare(rows, data, initial=None, ignore_outages=False):
    opts = data["options"]
    entries = v4_lab.night_entries(rows, data)
    for entry in entries:
        entry["pv_p50_used"] = rows.loc[
            pd.to_datetime(entry["starts_utc"], utc=True), "V3"
        ].tolist()
    errors = daily_errors(rows)
    decisions = []
    cache = {}

    def choose(name, times, fc, soc, battery, prices):
        start = times[0]
        reserve = [
            min(battery.max_soc, battery.min_soc + k / battery.capacity_kwh)
            for k in fc["reserve_kwh_by_hour"]
        ]
        base = plan.policy.night_scenario(opts, soc, reserve, fc["outage"], fc["agreement"])["pv"]
        preferred = 0 if base == "p10" else 1
        paths = samples(errors, start, fc)
        protect = name == "guarded" and fc["outage"] and base == "p10"
        choices = [preferred] if protect or len(paths) < 10 else WEIGHTS
        best = None
        for w in choices:
            key = (start, soc, w)
            if key not in cache:
                curve = np.asarray(fc["pv_p10_used"]) * (1 - w) + np.asarray(fc["pv_p50_used"]) * w
                settings, floors = plan.targets(
                    opts,
                    data["zones"],
                    times,
                    dict(fc, pv_adaptive_used=curve.tolist()),
                    soc,
                    "adaptive",
                    0,
                )
                expected = (
                    np.mean(
                        [
                            cost(
                                battery,
                                soc,
                                settings,
                                times,
                                prices,
                                fc["load_p50_used"],
                                pv,
                                opts["tariff_cheap_price"],
                            )
                            for pv in paths
                        ]
                    )
                    if len(paths)
                    else 0
                )
                cache[key] = (expected, settings, floors)
            expected, settings, floors = cache[key]
            rank = (round(expected, 6), abs(preferred - w))
            if best is None or rank < best[0]:
                best = rank, w, settings, floors
        _, w, settings, floors = best
        decisions.append(
            {
                "date": str(start.tz_convert(opts["time_zone"]).date()),
                "model": name,
                "history_days": len(paths),
                "weight_p50": w,
                "protected": protect,
            }
        )
        return f"{w:.0%} P50", settings, floors

    run = plan.run(
        dict(data, log=entries),
        initial,
        ignore_outages,
        scenarios=("balanced", "adaptive", "guarded"),
        chooser=choose,
    )
    records = []
    for day in run["days"]:
        for model, variant in day["variants"].items():
            records.append(
                dict(
                    date=day["date"],
                    model=model,
                    initial=run["initial"],
                    soc_07=variant.pop("trace")[6],
                    **variant,
                )
            )
    return pd.DataFrame(records).merge(pd.DataFrame(decisions), how="left", on=["date", "model"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("hours", type=Path, help="hours.csv produced by v4_lab")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    site, audit = lab.load_site(args.archive, None)
    data = v4_lab.snapshot(args.archive, site, audit)
    rows = pd.read_csv(args.hours, index_col=0, parse_dates=[0])
    args.output.mkdir(parents=True, exist_ok=True)
    table = compare(rows, data)
    table.to_csv(args.output / "nights.csv", index=False)
    summary = lab.energy_summary(table, data["options"])
    summary.to_csv(args.output / "summary.csv")
    print(summary.to_string())
