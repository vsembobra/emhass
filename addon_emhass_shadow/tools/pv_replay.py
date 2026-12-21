"""Offline Solar Reserve diagnostics. Run pv_replay.py output/*.zip (one JSON per site)."""

import gzip
import json
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

ADDON = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ADDON / "app"), str(ADDON / "src")]

import learning  # noqa: E402
import pipeline as p  # noqa: E402
import plan_lab  # noqa: E402
import pv_lab  # noqa: E402
import retrain  # noqa: E402


def walk_forward(geometry, audit, weather, opts):
    frame = p.pv_weather_frame(geometry, weather, audit.index, "_previous_day1")
    limited = p.pv_sink_limited_mask(audit, opts.get("max_charge_kw"))
    exact = learning.pv_target_mask(audit) & ~limited
    lower = audit.pv_filter.isin(["keep", "grid_quality", "possible_curtailment"]) & (
        limited | (audit.pv_filter == "possible_curtailment")
    )
    frame["pv_measured_kw"] = audit.pv_measured_kw.where(exact | lower).to_numpy()
    frame = frame.dropna(subset=["pv_measured_kw", "poa_forecast_kw"])
    bound = pd.Series(lower.to_numpy(), index=audit.index + p.HALF_HOUR).reindex(frame.index)
    # Train strictly before each of the last four months. Leave a full day between sets.
    months = pd.date_range(
        frame.index[-1].normalize().replace(day=1) - pd.DateOffset(months=3), periods=4, freq="MS"
    )
    results = []
    for start in months:
        train = frame[frame.index < start - pd.Timedelta(days=1)]
        test = frame[
            ~bound & (frame.index >= start) & (frame.index < start + pd.DateOffset(months=1))
        ]
        if test.empty or (~bound.loc[train.index]).sum() < 24:
            continue
        errors = {}
        for name, cls in [("base", p.PvQuantileBundle), ("weather", pv_lab.WeatherBundle)]:
            model = cls.fit(
                train,
                geometry,
                params={"n_jobs": 1},
                sample_weight=retrain.recency_weights(train.index),
                lower_bound=bound.loc[train.index],
            )
            pred = model.predict(test)
            errors[name] = pred.pv_p50_kw - test.pv_measured_kw
        results.append(pd.DataFrame(errors))
    if not results:
        return {}
    e = pd.concat(results)
    return {
        "hours": len(e),
        "days": e.index.normalize().nunique(),
        "mae_kw": e.abs().mean().round(4).to_dict(),
        "monthly_mae": e.abs().groupby(e.index.strftime("%Y-%m")).mean().round(4).to_dict(),
        "layers": [k for k in frame if k.startswith("cloud_cover_") and k != "cloud_cover_pct"],
    }


def replay(path):
    with ZipFile(path) as z:

        def read(key):
            data = z.read("data/" + key)
            if key.endswith(".gz"):
                data = gzip.decompress(data)
            return list(map(json.loads, data.splitlines())) if "jsonl" in key else json.loads(data)

        def table(key):
            rows = pd.DataFrame(read(key + ".jsonl.gz"))
            rows.index = pd.to_datetime(rows.start_utc, utc=True, format="mixed")
            return rows.sort_index()

        reports = [
            read(k[5:])
            for k in sorted(z.namelist())
            if k.startswith("data/shadow_reports/") and k.endswith(".json.gz")
        ]
        latest = reports[-1]
        opts = {**read("options.json"), **latest["site"]}
        arrays = latest["data"]["pv_arrays"]
        opts.update({"panel_" + k: arrays[0][k] for k in ("kwp", "tilt_deg", "azimuth_deg")})
        opts["extra_pv_arrays"] = arrays[1:]
        geometry = p.site_pv_geometry(opts)
        recorded = read("weather_previous_day1.location.json.gz")
        if any(recorded[k] != opts[k] for k in ("latitude", "longitude")):
            raise ValueError("Previous-day weather belongs to another location")
        audit = p.clear_false_curtailment(table("hourly_audit"))
        weather = table("weather_previous_day1")
        by_issue = {}
        for name in sorted(z.namelist()):
            if name.startswith("data/forecast_archive/") and name.endswith(".jsonl.gz"):
                by_issue.update({r["issue_utc"]: r for r in read(name[5:])})
        by_issue.update({r["issue_utc"]: r for r in read("forecast_log.jsonl.gz")})
        log = [by_issue[k] for k in sorted(by_issue)]
        site = [opts["latitude"], opts["longitude"], True, arrays]
        # Older versions omitted weather_site when a provider timed out.
        # Require the current model version and matching site report for that date.
        confirmed = {
            r["issue_utc"][:10]
            for r in reports
            if r["site"] == latest["site"] and r["data"].get("pv_arrays") == arrays
        }
        version = log[-1]["pv"]["version"]
        entries = [
            e
            for e in log
            if e.get("weather_site") == site
            or (
                "weather_site" not in e
                and version
                and e["pv"]["version"] == version
                and e["issue_utc"][:10] in confirmed
            )
        ]
        entries.sort(key=lambda e: e["issue_utc"])
        actual = (
            learning.actual_series(audit, "pv")
            .where(~p.pv_sink_limited_mask(audit, opts.get("max_charge_kw")))
            .dropna()
        )
        past, tests = [], {}
        for entry in entries:
            issue = pd.Timestamp(entry["issue_utc"])
            hours = pd.to_datetime(entry["starts_utc"], utc=True)
            # Use only the archive snapshot recorded during this issue hour.
            files = [
                k
                for k in z.namelist()
                if k.startswith("data/weather_archive/" + issue.strftime("%Y%m%dT%H"))
            ]
            if not files:
                continue
            key = min(files)
            received = pd.to_datetime(Path(key).name[:16], format="%Y%m%dT%H%M%SZ", utc=True)
            inputs = p.pv_weather_frame(geometry, p._weather_frame(read(key[5:])), hours)
            entry["physical_kw"] = inputs.poa_forecast_kw.tolist()
            entry["cloud_pct"] = inputs.cloud_cover_pct.tolist()
            scores = pv_lab.weights(past, actual, issue)
            cap = np.minimum(
                geometry.kwp, 1.2 * p.clear_sky_power_kw(geometry, hours + p.HALF_HOUR).to_numpy()
            )
            recent = pv_lab.recent_mix(past, actual, issue)
            mix, adjusted = pv_lab.predict(entry, scores, recent, cap)
            entry["shadow_mix"] = mix
            entry["pv_adaptive_used"] = adjusted
            entry["baseline_kw"] = entry.get("baseline_kw", entry["pv_p50_used"])
            entry["shadow_nowcast"] = adjusted
            decisions = pv_lab.select(past, actual, issue, opts["time_zone"])
            entry["pv_selected_used"] = pv_lab.choose(
                entry, decisions, entry["pv_p10_used"], entry["pv_p90_used"]
            )
            past.append(entry)
            for i, stamp in enumerate(hours):
                if received < stamp and stamp in actual:
                    tests[stamp] = (
                        np.array(
                            [
                                entry["baseline_kw"][i],
                                mix[i],
                                adjusted[i],
                                entry["pv_selected_used"][i],
                            ]
                        )
                        - actual[stamp]
                    )
        result = {
            "archive": path.name,
            "kwp": geometry.kwp,
            "walk_forward": walk_forward(geometry, audit, weather, opts),
            "runs": len(past),
            "verified_hours": len(tests),
        }
        if tests:
            result["issued_mae_kw"] = dict(
                zip(
                    ["current", "mix", "adaptive", "selected"],
                    np.abs(list(tests.values())).mean(axis=0).round(4),
                    strict=True,
                )
            )
        result["battery"] = battery(latest, audit, past)
        result["night_test"] = night_test(latest, audit, weather, opts, log)
        tz = opts["time_zone"]
        start = audit.index[-1].tz_convert(tz).normalize()
        selected = plan_lab.select_forecast(past, start)
        if selected:
            _, curves, issued = selected
            result["last_day"] = {
                "issued": issued,
                "date": str(start.date()),
                "p50": round(sum(curves["pv_p50_used"][:24]), 2),
                "adaptive": round(sum(curves["pv_adaptive_used"][:24]), 2),
            }
        return result


def night_test(report, audit, weather, opts, log):
    """Counterfactual with today's geometry, recorded reserve/load, day-ahead weather only."""
    tz = opts["time_zone"]
    end = min(audit.index[-1], weather.index[-1]).tz_convert(tz).normalize()
    start = end - pd.Timedelta(days=14)
    train = audit[audit.index < start - pd.Timedelta(days=1)]
    if len(train) < 24 or not log or pd.Timestamp(log[0]["issue_utc"]) >= start:
        return {"status": "insufficient history"}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "model"
        comparison = retrain._fit_pv(path, train, opts, weather)
        bundle = p.PvQuantileBundle.load(path)
    options = report["replay"]["options"].copy()
    hypothetical = not options["tariff_enabled"]
    if hypothetical:
        options.update(
            tariff_enabled=True,
            tariff_cheap_windows="23:00-07:00",
            tariff_cheap_price=1.0,
            tariff_normal_price=2.0,
        )
    daily = []
    for date in pd.date_range(start, end, freq="D", inclusive="left"):
        selected = plan_lab.select_forecast(log, date)
        if not selected:
            continue
        times, fc, issued = selected
        stamps = times[:24]
        inputs = p.pv_weather_frame(bundle.geometry, weather, stamps, "_previous_day1")
        if inputs.poa_forecast_kw.isna().any():
            continue
        prediction = bundle.predict(inputs)
        row = {k: v[:24] for k, v in fc.items() if isinstance(v, list)}
        for q in ("p10", "p50", "p90"):
            row[f"pv_{q}_used"] = prediction[f"pv_{q}_kw"].tolist()
        source = next(r for r in log if r["issue_utc"] == issued)
        row.update(
            issue_utc=issued,
            starts_utc=[t.isoformat() for t in stamps],
            outage_regime=source["outage_regime"],
            pv={"p50": row["pv_p50_used"]},
            physical_kw=inputs.poa_forecast_kw.tolist(),
        )
        row["agreement"] = pv_lab.summary(row, row["pv_p50_used"], False)["agreement"]
        daily.append(row)
    result = {
        "hypothetical_tariff": hypothetical,
        "candidate": comparison.get("candidate", "base"),
        "validation": comparison.get("pv_mae_kw"),
        "days": len(daily),
    }
    if len(daily) != 14:
        return result
    rows = audit.loc[(audit.index >= start - plan_lab.HOUR) & (audit.index < end)]
    if (
        len(rows) != 337
        or rows[["pv_measured_kw", "load_kw", "critical_load_kw"]].isna().any().any()
    ):
        return {**result, "status": "incomplete measurements"}
    outages = [
        {"start": t, "end": t + plan_lab.HOUR, "interrupted": False}
        for t in rows.index[rows.raw_grid_status == "outage"]
    ]
    data = {
        "options": options,
        "zones": report["advisory"]["programs"],
        "log": daily,
        "outages": outages,
        "audit": rows.assign(start=rows.index).to_dict("records"),
    }
    modes = ("p10", "p50", "p90", "resilience", "balanced", "economy")
    result["continuous"] = {}
    for mode in modes:
        try:
            continuous = plan_lab.run(data, scenarios=(mode,))["days"]
            result["continuous"][mode] = summarize(continuous, (mode,))[mode]
        except ValueError as error:
            result["continuous"][mode] = {"status": str(error)}
    # Matched, independent days start all variants at the same measured SOC.
    matched = []
    skipped = {}
    for i, row in enumerate(daily):
        single = dict(data, log=[row], audit=data["audit"][24 * i : 24 * i + 25])
        try:
            matched.extend(plan_lab.run(single, scenarios=modes)["days"])
        except ValueError as error:
            skipped[row["starts_utc"][0]] = str(error)
    result.update(matched=summarize(matched, modes), skipped=skipped)
    return result


def summarize(days, modes):
    result = {"days": len(days)}
    if not days:
        return result
    for mode in modes:
        runs = [d["variants"][mode] for d in days]
        result[mode] = {
            k: round(sum(r[k] for r in runs), 3)
            for k in ("cost", "cheap", "peak", "spill", "unmet", "below")
        }
        result[mode]["end_soc"] = round(runs[-1]["end"], 3)
        result[mode]["average_end_soc"] = round(sum(r["end"] for r in runs) / len(runs), 4)
        result[mode]["scenarios"] = {
            q: sum(r["scenario"] == q for r in runs) for q in ("p10", "p50", "p90")
        }
    return result


def battery(report, audit, log):
    opts = report["replay"]["options"]
    if not opts["tariff_enabled"]:
        return "tariff disabled"
    rows = audit.loc[audit.index >= pd.Timestamp(log[0]["issue_utc"])] if log else audit.iloc[:0]
    outages = [
        {"start": t, "end": t + plan_lab.HOUR, "interrupted": False}
        for t in rows.index[rows.raw_grid_status == "outage"]
    ]
    data = {
        "options": opts,
        "zones": report["advisory"]["programs"],
        "log": log,
        "outages": outages,
        "audit": rows.assign(start=rows.index).to_dict("records"),
    }
    if len(rows) < 24:
        return "not enough complete days"
    try:
        days = plan_lab.run(data, scenarios=("p50", "p10", "adaptive"))["days"]
    except ValueError as error:
        return str(error)
    return {
        r["date"]: {
            k: {m: round(v[m], 3) for m in ("cheap", "spill", "unmet", "below", "end")}
            for k, v in r["variants"].items()
        }
        for r in days
    }


if __name__ == "__main__":
    for filename in sys.argv[1:]:
        print(json.dumps(replay(Path(filename)), allow_nan=False), flush=True)
