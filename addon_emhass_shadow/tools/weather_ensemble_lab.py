"""Offline previous-day weather model replay. Input and output indices are UTC hour starts."""

import argparse
import gzip
from pathlib import Path
from zipfile import ZipFile

import ensemble_lab as lab
import numpy as np
import pandas as pd

DAY = pd.Timedelta(days=1)


def source_curve(site, audit, weather, index):
    """Refit each source on the same station measurements every four weeks."""
    geo = lab.p.site_pv_geometry(site)
    frame = lab.p.pv_weather_frame(geo, weather, audit.index, "_previous_day1")
    test = lab.p.pv_weather_frame(geo, weather, index, "_previous_day1")
    return fit_curve(site, audit, geo, frame, test, lab.pv_lab.WeatherBundle)


def fit_curve(site, audit, geo, frame, test, bundle):
    """Walk forward on mid-hour features and return predictions at hour starts."""
    index = test.index - lab.p.HALF_HOUR
    limited = lab.p.pv_sink_limited_mask(audit, site.get("max_charge_kw"))
    lower = audit.pv_filter.isin(["keep", "grid_quality", "possible_curtailment"]) & (
        limited | audit.pv_filter.eq("possible_curtailment")
    )
    allowed = (lab.p.learning.pv_target_mask(audit) & ~limited) | lower
    frame["pv_measured_kw"] = audit.pv_measured_kw.where(allowed).to_numpy()
    frame = frame.dropna(subset=["poa_forecast_kw", "pv_measured_kw"])
    bounds = pd.Series(lower.to_numpy(), index=audit.index + lab.p.HALF_HOUR)
    predictions = pd.Series(np.nan, index=index)
    for start in pd.date_range(index.min(), index.max(), freq="28D"):
        train = frame.loc[frame.index < start - DAY]
        group = test.loc[(test.index >= start) & (test.index < start + 28 * DAY)].dropna(
            subset=["poa_forecast_kw"]
        )
        if len(train) < 80 or group.empty or (~bounds.loc[train.index]).sum() < 48:
            continue
        model = bundle.fit(
            train,
            geo,
            sample_weight=lab.retrain.recency_weights(train.index),
            lower_bound=bounds.loc[train.index],
        )
        predictions.loc[group.index - lab.p.HALF_HOUR] = model.predict(group).pv_p50_kw.to_numpy()
    return predictions


def blend(rows, sources):
    """One weight vector per day. Only past, matched, clean daylight targets."""
    errors = rows[sources].sub(rows.target, axis=0).abs().dropna()
    result = []
    for _, day in rows.groupby("date"):
        start = day.index[0]
        past = errors.loc[
            (errors.index >= start - 45 * DAY) & (errors.index < start - pd.Timedelta(hours=1))
        ]
        if len(past) >= 30 and past.index.normalize().nunique() >= 7:
            weights = (past.mean() + 0.05) ** -2
        else:
            weights = pd.Series(1.0, index=sources)
        # Auto tracks ICON closely in this region. Give the pair one vote.
        if "auto" in sources and "icon" in sources:
            weights.loc[["auto", "icon"]] *= 0.5
        result.append(day[sources] @ (weights / weights.sum()))
    return pd.concat(result)


def score(rows, sources, out):
    rows = rows.copy()
    rows["WE"] = blend(rows, sources)
    rows["hybrid"] = blend(rows, ["V3", "WE"])
    models = ["V3", "WE", "hybrid", *sources]
    # Exploratory ablations, scored on exactly the same observations.
    if "ecmwf" in sources:
        rows["V3_ECMWF"] = blend(rows, ["V3", "ecmwf"])
        models.append("V3_ECMWF")
    if "gfs" in sources and len(sources) > 1:
        rows["no_gfs"] = blend(rows, [k for k in sources if k != "gfs"])
        rows["V3_no_gfs"] = blend(rows, ["V3", "no_gfs"])
        models.append("V3_no_gfs")
    eligible = rows.active & rows[models].notna().all(axis=1)
    matched = rows[eligible & rows.target.notna()]
    complete = (eligible | (rows.hour < 4)) & rows.valid & rows[models].notna().all(axis=1)
    dates = rows.loc[complete].groupby("date").size()
    daily = rows[["actual", *models]].groupby(rows.date).sum().loc[dates[dates == 24].index]
    out.mkdir(exist_ok=True, parents=True)
    rows.to_csv(out / "hours.csv", index_label="start_utc")
    daily.to_csv(out / "days.csv")
    print(out, len(matched), len(daily))
    print(
        pd.DataFrame(
            {
                "W": 1000 * matched[models].sub(matched.target, axis=0).abs().mean(),
                "kWh": daily[models].sub(daily.actual, axis=0).abs().mean(),
            }
        )
    )


def prepare(site, audit, baseline):
    d = pd.read_csv(baseline, index_col=0, parse_dates=[0])
    h = audit.reindex(d.index)
    pv = h.pv_measured_kw
    frozen = pv.eq(pv.shift()) & pv.gt(0)
    clean = lab.p.learning.pv_target_mask(h) & ~lab.p.pv_sink_limited_mask(
        h, site.get("max_charge_kw")
    )
    clean &= ~frozen & ~frozen.shift(-1, fill_value=False)
    d["actual"] = pv
    d["valid"] = (
        pv.notna()
        & (h.pv_filter.eq("outside_daylight") | clean)
        & ((d.elevation <= 10) | d.target.notna())
    )
    d["target"] = d.target.where(clean & (d.elevation > 10))
    return d


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--regional-ecmwf", type=Path)
    parser.add_argument("--source", action="append", default=[], help="model=previous_day1.csv")
    args = parser.parse_args()
    site, audit = lab.load_site(args.archive, None)
    audit = audit[~audit.index.duplicated(keep="last")]
    rows = prepare(site, audit, args.baseline)
    weather = {"auto": lab.weather_history(args.archive, site)}
    if args.regional_ecmwf:
        with ZipFile(args.regional_ecmwf) as z:
            key = "data/weather_models/ecmwf/weather_previous_day1.jsonl.gz"
            w = pd.read_json(gzip.GzipFile(fileobj=z.open(key)), lines=True)
            w.index = pd.to_datetime(w.start_utc, utc=True, format="mixed")
            weather["ecmwf"] = w
    for spec in args.source:
        name, path = spec.split("=", 1)
        weather[name] = pd.read_csv(path, index_col=0, parse_dates=[0])
    for name, w in weather.items():
        rows[name] = source_curve(site, audit, w, rows.index)
    score(rows, list(weather), args.output)
