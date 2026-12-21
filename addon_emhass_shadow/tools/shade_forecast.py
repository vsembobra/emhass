"""Day-ahead P50 replay for two equal coplanar strings. No production writes."""

import argparse
import gzip
import json
import tempfile
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pvlib
from shade_lab import load_site, pipeline, shading

import retrain  # isort: skip

DAY = pd.Timedelta(days=1)
MODELS = ["base", "direct", "guarded"]


def weather_history(archive, opts):
    with zipfile.ZipFile(archive) as z:
        loc = json.loads(gzip.decompress(z.read("data/weather_previous_day1.location.json.gz")))
        if any(loc[k] != opts[k] for k in ("latitude", "longitude")):
            raise ValueError("Weather archive belongs to a different location")
        with gzip.GzipFile(fileobj=z.open("data/weather_previous_day1.jsonl.gz")) as stream:
            weather = pd.read_json(stream, lines=True)
    weather.index = pd.to_datetime(weather.start_utc, utc=True, format="mixed")
    return weather[~weather.index.duplicated(keep="last")].sort_index()


def corrections(rows, mapping, past):
    """A deficit on one half of the site only affects that half of station power."""
    loss = {}
    for array in mapping.get("arrays", []):
        for c in array["cells"]:
            if c["suspect"]:
                key = (c["az"], c["el"])
                loss[key] = max(loss.get(key, 0), c["deficit"] / 200)
    rows = rows.copy()
    rows["factor"] = [loss.get(key, 0) for key in zip(rows.az, rows.el, strict=True)]
    rows["direct"] = rows.base * (1 - rows.factor)
    rows["guarded"] = rows.base
    if not past.empty:
        # Past out-of-sample errors only. A learned shadow needs no second discount.
        errors = past.assign(error=past.base - past.actual)
        medians = errors.groupby(["az", "el", "date"]).error.median().groupby(level=[0, 1])
        for key in loss:
            if medians.size().get(key, 0) < shading.MIN_DAYS:
                continue
            mask = (rows.az == key[0]) & (rows.el == key[1])
            cap = max(0, medians.median()[key])
            rows.loc[mask, "guarded"] = np.maximum(rows.direct[mask], rows.base[mask] - cap)
    return rows


def evaluation_rows(scored, audit, stats, split):
    """Use observed MPPT ratios only for a secondary breakdown after prediction."""
    pv = audit.pv_measured_kw
    repeated = pv.eq(pv.shift()) & pv.gt(0) & (pv.index.to_series().diff() == pd.Timedelta(hours=1))
    frozen = repeated | repeated.shift(-1, fill_value=False)
    rows = scored.loc[~frozen.reindex(scored.index)].copy()
    first, second = [
        pd.Series(
            {pipeline._stat_hour(r["start"]): r.get("mean") for r in stats[key]}, dtype=float
        ).reindex(rows.index)
        / 1000
        for key in split
    ]
    matches = (first + second - rows.actual).abs() <= 0.1 + 0.1 * rows.actual
    rows["pv1_deficit_observed"] = (
        matches & (second > 0) & (first >= 0) & (first <= (1 - shading.DEFICIT) * second)
    )
    return rows


def simulate(archive, statistics, split):
    if len(set(split)) != 2:
        raise ValueError("Two independent MPPTs required")
    opts, audit = load_site(archive, split)
    weather = weather_history(archive, opts)
    stats = json.loads(Path(statistics).read_text())
    if not all(stats.get(k) for k in split):
        raise ValueError("Missing MPPT statistics")
    audit = audit[~audit.index.duplicated(keep="last")]
    # The pair only changes the map. Keep the original station geometry for training.
    site = dict(opts, panel_kwp=opts["panel_kwp"] * 2, extra_pv_arrays=[])
    location = pvlib.location.Location(site["latitude"], site["longitude"])
    limited = pipeline.pv_sink_limited_mask(audit, site.get("max_charge_kw"))
    exact = pipeline.learning.pv_target_mask(audit) & ~limited
    opts_tz = opts["time_zone"]
    scored = pd.DataFrame()
    first = audit.index.min().tz_convert(opts_tz).normalize() + 35 * DAY
    last = min(audit.index.max(), weather.index.max() - pd.Timedelta(hours=1))
    with tempfile.TemporaryDirectory(prefix="shade-lab-") as tmp:
        folder = Path(tmp) / "pv"
        for start in pd.date_range(first, last.tz_convert(opts_tz), freq="7D"):
            cutoff = start - DAY
            train = audit.loc[audit.index < cutoff]
            test = audit.loc[
                exact
                & (audit.index >= start)
                & (audit.index < start + 7 * DAY)
                & (audit.index <= last)
            ]
            if test.empty or exact.loc[train.index].sum() < 48:
                continue
            retrain._fit_pv(folder, train, site, weather.loc[weather.index <= cutoff])
            model = pipeline.PvQuantileBundle.load(folder)
            frame = pipeline.pv_weather_frame(model.geometry, weather, test.index, "_previous_day1")
            sun = location.get_solarposition(frame.index)
            local = test.index.tz_convert(opts_tz)
            rows = pd.DataFrame(
                {
                    "date": local.date,
                    "hour": local.hour,
                    "az": (sun.azimuth.to_numpy() // 15 * 15).astype(int),
                    "el": (sun.apparent_elevation.to_numpy() // 10 * 10).astype(int),
                    "actual": test.pv_measured_kw,
                    "base": model.predict(frame).pv_p50_kw.to_numpy(),
                    "cutoff": cutoff.isoformat(),
                },
                index=test.index,
            )
            rows = rows.loc[
                (sun.apparent_elevation.to_numpy() > 0) & frame.poa_forecast_kw.notna().to_numpy()
            ].dropna()
            if rows.empty:
                continue
            # Restrict the audit before frozen-reading detection, including its shift(-1).
            clean = train.copy()
            clean.loc[limited.loc[train.index], "possible_pv_curtailment"] = True
            mapping = shading.analyze(opts, clean, stats, pipeline._stat_hour)
            past = scored.loc[scored.index < cutoff] if not scored.empty else scored
            scored = pd.concat([scored, corrections(rows, mapping, past)])
    if scored.empty:
        raise ValueError("No eligible hours")
    return evaluation_rows(scored, audit, stats, split)


def summary(rows):
    def score(group):
        diff = group[MODELS].sub(group.actual, axis=0)
        return {
            "hours": len(group),
            "days": group.date.nunique(),
            "mae_kw": diff.abs().mean().round(5).to_dict(),
            "bias_kw": diff.mean().round(5).to_dict(),
            "rmse_kw": diff.pow(2).mean().pow(0.5).round(5).to_dict(),
            "wins": diff.abs().lt(diff.base.abs(), axis=0).sum().to_dict(),
            "losses": diff.abs().gt(diff.base.abs(), axis=0).sum().to_dict(),
        }

    groups = {
        "daylight": rows,
        "morning_06_11": rows[rows.hour.between(6, 10)],
        "mapped": rows[rows.factor > 0],
        "mapped_pv1_deficit": rows[(rows.factor > 0) & rows.pv1_deficit_observed],
        "guarded_changes": rows[rows.guarded != rows.base],
    }
    return {k: score(v) if len(v) else {"hours": 0} for k, v in groups.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive")
    parser.add_argument("statistics")
    parser.add_argument("--equal-split", nargs=2, required=True)
    parser.add_argument("--csv")
    args = parser.parse_args()
    rows = simulate(args.archive, args.statistics, args.equal_split)
    if args.csv:
        rows.to_csv(args.csv, index_label="start_utc")
    print(json.dumps(summary(rows), indent=2, allow_nan=False))
