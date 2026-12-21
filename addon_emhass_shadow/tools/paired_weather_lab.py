"""Compare one joint PV model to one averaged-input model on frozen V5 replay dates."""

import argparse
from pathlib import Path

import pandas as pd
import weather_ensemble_lab as weather_lab

lab = weather_lab.lab
MODELS = ["V3", "V5", "average", "paired"]
FIELDS = (
    "poa_forecast_kw",
    "cloud_cover_pct",
    "temp_air_c",
    "direct_normal_irradiance",
    "diffuse_radiation",
)


class PairedBundle(lab.pv_lab.WeatherBundle):
    def _features(self, frame):
        features, clear = super()._features(frame)
        if not self.boosters and "ecmwf_sun_fraction" not in self.features:
            self.features += tuple("ecmwf_" + name for name in FIELDS) + ("ecmwf_sun_fraction",)
        for name in FIELDS:
            features["ecmwf_" + name] = frame["ecmwf_" + name]
        features["ecmwf_sun_fraction"] = features.ecmwf_poa_forecast_kw / clear.clip(lower=0.1)
        return features, clear


def inputs(auto, ecmwf):
    # Both experiments use the same time grid and fall back to Auto for missing ECMWF fields.
    base = auto[ecmwf.columns].astype(float)
    second = ecmwf.reindex(base.index).fillna(base)
    return base, second


def paired_frame(geo, base, second, index):
    frame = lab.p.pv_weather_frame(geo, base, index, "_previous_day1")
    extra = lab.p.pv_weather_frame(geo, second, index, "_previous_day1")
    return frame.join(extra[list(FIELDS)].add_prefix("ecmwf_"))


def compare(archive, ecmwf, previous, output):
    site, audit = lab.load_site(archive, None)
    audit = audit[~audit.index.duplicated(keep="last")]
    geo = lab.p.site_pv_geometry(site)
    auto, second = inputs(lab.weather_history(archive, site), ecmwf)
    rows = pd.read_csv(previous / "hours.csv", index_col=0, parse_dates=[0])
    days = pd.read_csv(previous / "days.csv", index_col=0)
    train = paired_frame(geo, auto, second, audit.index)
    test = paired_frame(geo, auto, second, rows.index)
    rows["paired"] = weather_lab.fit_curve(site, audit, geo, train, test, PairedBundle)
    rows["average"] = weather_lab.source_curve(site, audit, (auto + second) / 2, rows.index)
    sums = rows.groupby("date")[MODELS + ["actual"]].sum(min_count=24).loc[days.index]
    pd.testing.assert_frame_equal(sums[["actual", "V3", "V5"]], days[["actual", "V3", "V5"]])
    matched = rows.loc[rows.matched]
    if sums.isna().any().any() or matched[MODELS + ["target"]].isna().any().any():
        raise ValueError("Incomplete comparison")
    err = sums[MODELS].sub(sums.actual, axis=0).abs()
    hour = matched[MODELS].sub(matched.target, axis=0).abs()
    result = pd.DataFrame(
        {
            "mae_w": hour.mean() * 1000,
            "mae_kwh": err.mean(),
            "median_kwh": err.median(),
            "p90_kwh": err.quantile(0.9),
            "over_10": (err > 10).sum(),
            "wins_vs_average": err.lt(err.average, axis=0).sum(),
        }
    )
    output.mkdir(parents=True, exist_ok=True)
    result.to_csv(output / "summary.csv")
    sums.to_csv(output / "days.csv")
    rows[["date", "hour", "actual", "target", "matched", *MODELS]].to_csv(output / "hours.csv")
    print(output, len(hour), len(err), result.round(4).to_string(), sep="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("archive", "ecmwf", "previous", "output"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    compare(
        args.archive,
        pd.read_csv(args.ecmwf, index_col=0, parse_dates=[0]),
        args.previous,
        args.output,
    )
