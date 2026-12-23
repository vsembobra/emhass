"""Offline walk-forward PV regression across a private manifest of station periods."""

import argparse
import json
import sqlite3
import tempfile
from pathlib import Path

import backtest
import numpy as np
import pandas as pd
import plan_lab

import charts  # isort: skip
import data_store  # isort: skip
import discovery  # isort: skip
import learning  # isort: skip
import pipeline  # isort: skip
import pv_daily  # isort: skip
import retrain  # isort: skip

KEYS = ["station", "period", "date"]


def validate(cases):
    if not cases:
        raise ValueError("No station periods")
    seen = set()
    periods = set()
    for case in cases:
        days = pd.date_range(case["start"], case["end"])
        if not len(days) or case["step"] < 1 or case["period"] in periods:
            raise ValueError("Invalid or repeated period")
        periods.add(case["period"])
        keys = {(case["station"], day) for day in days}
        if keys & seen:
            raise ValueError("Station dates overlap")
        seen.update(keys)


def metrics(actual, forecast):
    error = forecast - actual
    return {
        "days": len(error),
        "mae": float(error.abs().mean()),
        "bias_pct": float(100 * error.sum() / actual.sum()) if actual.sum() else None,
        "over_kwh": float(error.clip(lower=0).sum()),
        "large_misses": int((error.abs() > 10).sum()),
    }


def compare(current, reference):
    before = reference[KEYS + ["clean", "actual", "forecast"]].rename(
        columns={"forecast": "reference"}
    )
    paired = current.merge(before, how="outer", on=KEYS, suffixes=("", "_prior"), validate="1:1")
    if (
        not np.isfinite(paired[["forecast", "reference"]]).all().all()
        or not np.allclose(paired.actual, paired.actual_prior, rtol=0, atol=1e-5)
        or not paired.clean.equals(paired.clean_prior)
    ):
        raise ValueError("Reference dates, actuals or quality flags differ")
    return paired.drop(columns=["actual_prior", "clean_prior"])


def settings(case, data):
    if "location" in case:
        site = discovery.effective(json.loads(Path(case["location"]).read_text()), None)
    else:
        site = discovery.load_options(data)
    site.update(case.get("options", {}))
    for index, date in case.get("array_start", {}).items():
        site["extra_pv_arrays"][int(index)]["start"] = date
    for index in sorted(case.get("exclude_arrays", []), reverse=True):
        site["extra_pv_arrays"].pop(index)
    return site


def hourly(data, name):
    frame = data_store.read_frame(data / name)
    frame.index = pd.to_datetime(frame.start_utc, utc=True, format="mixed")
    if not frame.index.is_unique:
        raise ValueError("Duplicate hourly observations")
    return frame.sort_index()


def predict(case, site, audit, weather, folder):
    """Carry the incumbent across blocks, never across stations or installations."""
    days = pd.date_range(case["start"], case["end"], tz=site["time_zone"])
    step = case["step"]
    for n in range(0, len(days), step):
        block = days[n : n + step]
        cutoff = block[0] - pd.Timedelta(hours=24)
        retrain._fit_pv(folder, audit.loc[audit.index < cutoff], site, weather.loc[:cutoff])
        model = pipeline.PvQuantileBundle.load(folder)
        hours = charts.day_hours(block[0]).append([charts.day_hours(day) for day in block[1:]])
        inputs = pipeline.pv_weather_frame(model.geometry, weather, hours, "_previous_day1")
        forecast = model.predict(inputs).set_axis(hours)
        known = inputs[["poa_forecast_kw", "cloud_cover_pct", "temp_air_c"]].notna().all(axis=1)
        forecast.loc[~known.to_numpy(), :] = np.nan
        for day in block:
            yield day, forecast.loc[charts.day_hours(day)]


def strict_soc(audit):
    """Sensitivity test only. Preserve real targets and masks for scoring."""
    trial = audit.copy()
    high = audit.soc_mean.ge(0.90) | audit.soc_max.ge(0.95)
    suspect = high & audit.export_kwh.le(0.01) & learning.pv_target_mask(audit)
    trial.loc[suspect, "pv_filter"] = "possible_curtailment"
    return trial


def evaluate(case, data, folder, *, strict=False):
    site = settings(case, data)
    audit = hourly(data, "hourly_audit.jsonl")
    weather = hourly(data, "weather_previous_day1.jsonl")
    rows, curves = [], {}
    training = strict_soc(audit) if strict else audit
    for day, forecast in predict(case, site, training, weather, folder):
        light = charts.daylight_hours(day, site, audit)
        if not len(light) or forecast.isna().any().any():
            continue
        lo, mid, hi = (forecast[f"pv_{q}_kw"] for q in ("p10", "p50", "p90"))
        if (
            not np.isfinite(forecast).all().all()
            or not ((0 <= lo) & (lo <= mid) & (mid <= hi)).all()
        ):
            raise ValueError("Invalid forecast band")
        chunk = audit.reindex(light)
        actual = chunk.pv_measured_kw
        if actual.isna().any() or not np.isfinite(actual).all() or (actual < 0).any():
            continue
        measured = pv_daily.classify(chunk)
        clean = measured is not None and not measured[1].any()
        limited = charts.throttled_hours(chunk)
        missing = (actual - mid.loc[light]).clip(lower=0)
        rows.append(
            {
                "station": case["station"],
                "period": case["period"],
                "date": str(day.date()),
                "clean": clean,
                "actual": actual.sum(),
                "forecast": mid.sum(),
                "limited_hours": int(limited.sum()),
                "limited_min_kwh": missing[limited].sum() if measured is not None else None,
            }
        )
        curves[day] = mid
    if not rows or not any(r["clean"] for r in rows):
        raise ValueError(f"No comparable days in {case['period']}")
    night = nights(case, site, data, audit, curves) if case.get("night") else []
    return rows, night


def night_entry(log, day):
    eligible = [r for r in log if r.get("pv_available") is not False and r.get("load_p50_used")]
    selected = plan_lab.select_forecast(eligible, day)
    if not selected:
        return None
    times, fc, issue = selected
    return {
        "issue_utc": issue,
        "starts_utc": times[:24].astype(str).tolist(),
        **{k: v[:24] for k, v in fc.items() if isinstance(v, list)},
    }


def nights(case, site, data, audit, curves):
    """Isolated midnight plans. Only PV changes, all runs start at the same observed SOC."""
    if isinstance(case["night"], str):
        inputs = json.loads(Path(case["night"]).read_text())
        site = inputs["options"]
    else:
        reports = data_store.json_paths(data / "shadow_reports")
        zones = data_store.read_json(reports[-1])["advisory"]["programs"]
        with sqlite3.connect(":memory:") as db:
            db.deserialize(data_store.read_bytes(data / "outages.sqlite"))
            outages = [
                {"start": a, "end": b, "interrupted": i}
                for a, b, i in db.execute(
                    "SELECT start,end,interrupted FROM outage_events WHERE cancelled=0"
                )
            ]
        inputs = {
            "zones": zones,
            "outages": outages,
            "log": learning.read_forecast_log(data / "forecast_log.jsonl"),
        }
    synthetic = not site.get("tariff_enabled")
    if synthetic:
        site = dict(
            site,
            tariff_enabled=True,
            tariff_normal_price=2.0,
            tariff_cheap_price=1.0,
            tariff_cheap_windows="23:00-07:00",
        )
    rows = []
    for day, curve in curves.items():
        if len(curve) != 24 or day.tz_convert("UTC") != curve.index[0]:
            continue
        entry = night_entry(inputs["log"], day)
        if not entry:
            continue
        soc = audit.soc_mean.get(curve.index[0] - plan_lab.HOUR)
        part = audit.reindex(curve.index)[
            ["pv_measured_kw", "load_kw", "critical_load_kw", "pv_filter"]
        ]
        if pd.isna(soc) or part.isna().any().any():
            continue
        row = {"period": case["period"], "date": str(day.date()), "synthetic_tariff": synthetic}
        for name, pv in (("logged", entry["pv_p50_used"]), ("candidate", curve.tolist())):
            snapshot = dict(
                inputs,
                options=site,
                log=[dict(entry, pv_p50_used=pv)],
                audit=part.assign(start=part.index).to_dict("records"),
            )
            run = plan_lab.run(snapshot, initial=float(soc), scenarios=("p50",))
            result = run["days"][0]["variants"]["p50"]
            for key in ("night_charge", "cheap", "peak", "below", "unmet", "end"):
                row[name + "_" + key] = result[key]
        rows.append(row)
    if not rows:
        raise ValueError(f"No matching nights in {case['period']}")
    return rows


def check_nights(current, reference):
    keys = ["period", "date", "synthetic_tariff"]
    matched = current.merge(
        reference, on=keys, how="outer", suffixes=("", "_prior"), validate="1:1"
    )
    failures = []
    for period, group in matched.groupby("period"):
        for key in ("candidate_below", "candidate_unmet"):
            values = group[[key, key + "_prior"]]
            if not np.isfinite(values).all().all():
                raise ValueError("Mismatched night observations")
            if values[key].sum() > values[key + "_prior"].sum() + 1e-6:
                failures.append(f"{period} {key}")
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--reference", type=Path)
    parser.add_argument(
        "--strict-soc",
        action="store_true",
        help="Test stronger SOC filtering on training data only",
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.reference and args.reference.resolve() == (args.output / "days.csv").resolve():
        parser.error("Choose a separate output directory to preserve the reference")
    cases = json.loads(args.manifest.read_text())
    validate(cases)
    rows, simulations = [], []
    for case in cases:
        print("Testing", case["period"], flush=True)
        with (
            backtest.open_archive(Path(case["archive"]).expanduser()) as data,
            tempfile.TemporaryDirectory() as tmp,
        ):
            series, replay = evaluate(case, data, Path(tmp) / "pv", strict=args.strict_soc)
        rows.extend(series)
        simulations.extend(replay)
    frame = pd.DataFrame(rows)
    if args.reference:
        reference = pd.read_csv(args.reference, dtype={"period": str, "station": str})
        if "forecast" not in reference:
            reference = reference.rename(columns={"old": "forecast"})
        frame = compare(frame, reference)
    failures = []
    night = pd.DataFrame(simulations)
    if args.reference and args.reference.with_name("night.csv").exists():
        prior = pd.read_csv(args.reference.with_name("night.csv"), dtype={"period": str})
        failures.extend(check_nights(night, prior))
    args.output.mkdir(parents=True, exist_ok=True)
    frame.to_csv(args.output / "days.csv", index=False)
    if simulations:
        night.to_csv(args.output / "night.csv", index=False)
    report = {}
    for period, part in frame.groupby("period"):
        exact = part[part.clean]
        score = metrics(exact.actual, exact.forecast)
        stats = {
            "measured_days": len(part),
            "measured": metrics(part.actual, part.forecast),
            "clean": score,
            "limited_min_kwh": float(part.limited_min_kwh.sum()),
        }
        if simulations:
            matched = night[night.period == period]
            if len(matched):
                stats["nights"] = {
                    "count": len(matched),
                    "synthetic_tariff": bool(matched.synthetic_tariff.iloc[0]),
                    **matched.drop(
                        columns=[
                            "period",
                            "date",
                            "synthetic_tariff",
                            "logged_end",
                            "candidate_end",
                        ]
                    )
                    .sum()
                    .to_dict(),
                }
        if args.reference:
            baseline = metrics(exact.actual, exact.reference)
            stats["reference"] = baseline
            for key in ("mae", "over_kwh", "large_misses", "bias_pct"):
                if score[key] is not None and abs(score[key]) > abs(baseline[key]) + 1e-4:
                    failures.append(f"{period} {key}")
        report[period] = stats
        print(period, len(exact), "days, MAE", round(score["mae"], 3))
    (args.output / "report.json").write_text(
        json.dumps(
            {"strict_soc": args.strict_soc, "periods": report, "regressions": failures},
            indent=2,
            allow_nan=False,
        )
    )
    if failures:
        raise SystemExit("Regressions: " + ", ".join(failures))


if __name__ == "__main__":
    main()
