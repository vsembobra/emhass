"""Offline, continuous TOU replay from a private Solar Reserve snapshot.

Run with python addon_emhass_shadow/tools/plan_lab.py inputs.json output.json.
Use only runs issued before local midnight. Keep the remaining horizon of the
chosen forecast. The model acts on day one alone, with no intraday replanning.
The site must have hourly TOU boundaries, no export and a two-rate tariff.
"""

import argparse
import json
import sys
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo

import pandas as pd

ADDON = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ADDON / "app"), str(ADDON / "src")]
import adapter  # noqa: E402
import optimize  # noqa: E402
import policy  # noqa: E402

from emhass.battery_backtest import Battery, Dispatch, ReplayStep, simulate  # noqa: E402

HOUR = pd.Timedelta(hours=1)
SCENARIOS = ("p50", "p10", "p90", "blend", "load_bias")


def select_forecast(log, start):
    start = start.tz_convert("UTC")
    prior = [run for run in log if pd.Timestamp(run["issue_utc"]) < start]
    if not prior:
        return None
    run = max(prior, key=lambda r: pd.Timestamp(r["issue_utc"]))
    index = pd.to_datetime(run["starts_utc"], utc=True)
    if start not in index:
        return None
    i = index.get_loc(start)
    times = index[i:]
    if len(times) < 24 or not times.equals(pd.date_range(start, periods=len(times), freq="h")):
        return None
    keys = ("pv_p10_used", "pv_p50_used", "pv_p90_used", "load_p50_used", "reserve_kwh_by_hour")
    if "pv_adaptive_used" in run:
        keys += ("pv_adaptive_used",)
    fc = {key: run[key][i:] for key in keys}
    if "agreement" in run:
        fc.update(agreement=run["agreement"], outage=run["outage_regime"])
    return times, fc, run["issue_utc"]


def split_hour(start, outages):
    """Only dispatch sees realised outages. Boundaries inside an hour split its energy."""
    end = start + HOUR
    cuts = {start, end}
    for a, b in outages:
        if a < end and b > start:
            cuts.update([max(a, start), min(b, end)])
    points = sorted(cuts)
    for left, right in zip(points, points[1:], strict=False):
        up = not any(a <= left < b for a, b in outages)
        yield left, (right - left) / HOUR, up


def targets(opts, zones, times, fc, soc, variant, bias):
    tz = ZoneInfo(opts["time_zone"])
    low, high = optimize.soc_bounds(opts)
    reserve = [min(high, low + k / opts["capacity_kwh"]) for k in fc["reserve_kwh_by_hour"]]
    caps = adapter.caps(opts)
    floors = [min(high, caps.ceil_soc(v)) for v in reserve]
    pv = fc["pv_p50_used"]
    sun = fc.get(f"pv_{variant}_used", pv)
    if variant == "blend":
        sun = [(a + b) / 2 for a, b in zip(pv, fc["pv_p10_used"], strict=True)]
    load = fc["load_p50_used"]
    if variant == "load_bias":
        load = [max(0, v + bias) for v in load]
    result = optimize.run_plan(
        times, pv, load, floors, soc, zones, opts, reserve_floors=reserve, pv_scenario_kw=sun
    )
    if not result or result["floor_relaxed"]:
        raise ValueError(f"No feasible reserve for {times[0]} ({variant})")
    flags = adapter.grid_charge_plan(
        zones, times[:24], tz, opts, reserve[:24], fc["pv_p10_used"][:24], result["soc_opt"], soc
    )
    enabled = {z["n"]: z["desired"] for z in flags}
    windows = optimize.zone_windows(zones, times[:24], tz)
    settings = {}
    for z in result["zone_targets"]:
        for i in windows[z["n"]].window:
            settings[i] = z["optimal_soc_pct"] / 100, enabled[z["n"]]
    return settings, floors


def dispatch(battery, soc, target, enabled, hours, surplus):
    if enabled and soc < target:
        power = (target - soc) * battery.capacity_kwh / (battery.charge_efficiency * hours)
        return Dispatch(target, -max(surplus, power))
    return Dispatch(target)


def run(data, initial=None, ignore_outages=False, scenarios=SCENARIOS, chooser=None):
    opts, zones = data["options"], data["zones"]
    if not opts["tariff_enabled"] or any(z["from"][3:5] != "00" for z in zones):
        raise ValueError("Requires two-rate tariff and hourly TOU boundaries")
    tz = ZoneInfo(opts["time_zone"])
    low, high = optimize.soc_bounds(opts)
    battery = Battery(
        opts["capacity_kwh"],
        low,
        high,
        opts["max_charge_kw"],
        opts["max_discharge_kw"],
        opts["charge_efficiency"],
        opts["discharge_efficiency"],
        export_limit_kw=0,
    )
    audit = pd.DataFrame(data["audit"]).set_index("start")
    audit.index = pd.to_datetime(audit.index, utc=True)
    audit = audit.sort_index()
    outages = [
        (pd.Timestamp(e["start"]), pd.Timestamp(e["end"]))
        for e in data["outages"]
        if e["end"] and not e["interrupted"] and not ignore_outages
    ]
    calendar = audit.groupby(audit.index.tz_convert(tz).date)
    rows, errors, socs = [], [], {}
    previous_end = None
    for date, part in calendar:
        if len(part) != 24 or part.index[0].tz_convert(tz).hour != 0:
            continue
        start = part.index[0]
        chosen = select_forecast(data["log"], start)
        if not chosen:
            continue
        times, fc, issue = chosen
        if not part.index.equals(times[:24]):
            raise ValueError(f"Incomplete or duplicate hours on {date}")
        if not socs:
            if initial is None:
                initial = float(audit.loc[start - HOUR, "soc_mean"])
            socs = dict.fromkeys(scenarios, initial)
        elif start != previous_end:
            raise ValueError("Cannot carry charge across a gap in the replay")
        previous_end = start + 24 * HOUR
        prices = optimize.tariff_prices(times[:24], tz, opts)
        # The prior day's error is known only at the next midnight.
        bias = mean(errors[-5:]) / 24 if len(errors) >= 5 else 0
        daily = {
            "date": str(date),
            "issue": issue,
            "horizon": len(times),
            "solar": sum(fc["pv_p50_used"][:24]),
            "pv": part.pv_measured_kw.sum(),
            "restricted": int((part.pv_filter == "possible_curtailment").sum()),
            "demand": part.load_kw.sum(),
            "load": sum(fc["load_p50_used"][:24]),
            "correction": 24 * bias,
            "variants": {},
        }
        for name, soc in socs.items():
            variant = name
            if name in policy.PRIORITIES:
                reserve = [min(high, low + k / opts["capacity_kwh"]) for k in fc["reserve_kwh_by_hour"]]
                variant = policy.night_scenario(dict(opts, priority_mode=name), soc, reserve,
                                                fc["outage"], fc["agreement"])["pv"]
            if chooser is not None and name in ("adaptive", "guarded"):
                variant, settings, floors = chooser(name, times, fc, soc, battery, prices)
            else:
                settings, floors = targets(opts, zones, times, fc, soc, variant, bias)
            result = {
                "cost": 0.0,
                "peak": 0.0,
                "cheap": 0.0,
                "night_charge": 0.0,
                "spill": 0.0,
                "unmet": 0.0,
                "below": 0.0,
                "outage": 0.0,
                "minimum": soc,
                "throughput": 0.0,
                "trace": [],
                "target": settings[0][0],
                "scenario": variant,
            }
            for i, (stamp, row) in enumerate(part.iterrows()):
                solar, load = row.pv_measured_kw, row.load_kw
                for at, hours, up in split_hour(stamp, outages):
                    step = ReplayStep(
                        at.to_pydatetime(),
                        hours,
                        solar,
                        load,
                        min(load, row.critical_load_kw),
                        up,
                        prices[i],
                    )
                    action = dispatch(battery, soc, *settings[i], hours, solar - load)
                    replay = simulate([step], battery, soc, lambda _, __, a=action: a)
                    result["cost"] += replay.net_cost
                    bucket = "cheap" if prices[i] == opts["tariff_cheap_price"] else "peak"
                    result[bucket] += replay.imported_kwh
                    if bucket == "cheap":
                        # Imported energy above direct demand is AC input to the battery.
                        result["night_charge"] += max(
                            0.0, replay.imported_kwh - max(0.0, load - solar) * hours
                        )
                    result["spill"] += replay.curtailed_kwh
                    result["unmet"] += replay.unserved_critical_kwh
                    result["outage"] += replay.outage_hours
                    result["throughput"] += abs(replay.final_soc - soc) * battery.capacity_kwh
                    soc = replay.final_soc
                    result["minimum"] = min(result["minimum"], soc)
                result["below"] += int(soc + 1e-7 < floors[i])
                result["trace"].append(round(soc * 100, 2))
            socs[name] = soc
            result["end"] = soc
            daily["variants"][name] = result
        errors.append(daily["demand"] - daily["load"])
        rows.append(daily)
    if not rows:
        raise ValueError("No complete days with prior forecasts")
    return {"days": rows, "initial": initial, "options": opts}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--initial", type=float)
    parser.add_argument("--ignore-outages", action="store_true")
    args = parser.parse_args()
    output = run(json.loads(args.snapshot.read_text()), args.initial, args.ignore_outages)
    args.output.write_text(json.dumps(output, allow_nan=False))
