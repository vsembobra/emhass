"""Prepare and test the latest verified diagnostics pack of each station."""

import argparse
import hashlib
import json
import re
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import pv_regression as suite

NAME = re.compile(r"solar_reserve_diagnostics_\d{4}-\d\d-\d\d_\d{4}(?: \(\d+\))?(?:\.zip)?")
ERRORS = (OSError, ValueError, KeyError, TypeError, EOFError, zipfile.BadZipFile)


@dataclass
class Pack:
    path: Path
    created: pd.Timestamp
    station: str
    audit: pd.DataFrame
    weather_end: pd.Timestamp
    digest: bytes


def digest(root):
    """Compare unpacked bytes including non-training files before disposal."""
    total = hashlib.sha256()
    for item in sorted(root.rglob("*")):
        if item.is_symlink():
            raise ValueError("linked file")
        if item.is_file():
            total.update(str(item.relative_to(root)).encode() + b"\0")
            with item.open("rb") as stream:
                total.update(hashlib.file_digest(stream, "sha256").digest())
    return total.digest()


def inspect_pack(path):
    if path.is_symlink() or not NAME.fullmatch(path.name):
        raise ValueError("not a diagnostics pack")
    with suite.backtest.open_archive(path) as data:
        if data.name != "data":
            raise ValueError("missing data directory")
        fingerprint = digest(data.parent)
        header = (data.parent / "README.txt").read_text()
        match = re.search(r"^created: (.+)$", header, re.M)
        if not header.startswith("Solar Reserve diagnostics\n") or not match:
            raise ValueError("missing diagnostics timestamp")
        created = pd.Timestamp(match[1]).tz_convert("UTC")
        site = suite.settings({}, data)
        location = [float(site[k]) for k in ("latitude", "longitude")]
        station = hashlib.sha256(json.dumps(location).encode()).hexdigest()[:12]
        audit = suite.hourly(data, "hourly_audit.jsonl")
        weather = suite.hourly(data, "weather_previous_day1.jsonl")
        if audit.empty or weather.empty or "shortwave_radiation_previous_day1" not in weather:
            raise ValueError("missing history")
        return Pack(path, created, station, audit, weather.index.max(), fingerprint)


def discover(inbox):
    packs = []
    for path in sorted(inbox.iterdir()):
        if not NAME.fullmatch(path.name) or path.is_symlink():
            continue
        try:
            packs.append(inspect_pack(path))
        except ERRORS as exc:
            print("Skipped", path.name, type(exc).__name__)
    return packs


def same_site(a, b):
    if a.station != b.station:
        return False
    if a.digest == b.digest:
        return True
    # Co-located sites and HA default coordinates are common. Require a
    # shared, varying signal on multiple days before discarding a snapshot.
    matched = False
    for key in ("load_kw", "pv_measured_kw"):
        if key not in a.audit or key not in b.audit:
            continue
        pairs = pd.concat([a.audit[key], b.audit[key]], axis=1).dropna()
        pairs = pairs[pairs.max(axis=1) > 0]
        if not pairs.iloc[:, 0].eq(pairs.iloc[:, 1]).all():
            return False
        if (
            len(pairs) >= 24
            and pairs.index.normalize().nunique() >= 2
            and pairs.iloc[:, 0].nunique() >= 10
        ):
            matched = True
    return matched


def groups(packs):
    stations = []
    for pack in sorted(packs, key=lambda p: p.created, reverse=True):
        matches = [g for g in stations if same_site(g[0], pack)]
        if not matches:
            stations.append([pack])
            continue
        newest = matches[0][0]
        if len(matches) > 1 or (pack.created == newest.created and pack.digest != newest.digest):
            raise ValueError("ambiguous diagnostics packs, nothing deleted")
        matches[0].append(pack)
    return stations


def make_case(pack, key, overrides, days):
    case = {"archive": str(pack.path), "station": key, "period": key, "step": 7}
    for name in ("options", "array_start"):
        if name in overrides:
            case[name] = overrides[name]
    with suite.backtest.open_archive(pack.path) as data:
        site = suite.settings(case, data)
    tz = site["time_zone"]
    last = min(pack.created, pack.weather_end, pack.audit.index.max()).tz_convert(tz)
    end = last.normalize() - pd.DateOffset(days=1)
    audit = suite.prepare_audit(pack.audit)
    exact, _ = suite.pipeline.pv_observations(audit, site.get("max_charge_kw"))
    boundary = suite.pipeline.pv_periods.latest(site)
    exact = exact.dropna()
    if boundary:
        exact = exact.loc[exact.index.tz_convert(tz).strftime("%Y-%m-%d") > boundary]
    start = max(audit.index.min().tz_convert(tz).normalize(), end - pd.DateOffset(days=days - 1))
    if boundary:
        start = max(start, pd.Timestamp(boundary, tz=tz) + pd.DateOffset(days=1))
    ready = exact.index[23].tz_convert(tz).normalize() + pd.DateOffset(days=2) if len(exact) >= 24 else None
    if ready is None or ready > end:
        case["fallback"] = True
    else:
        start = max(start, ready)
    if start > end:
        raise ValueError("no days after installation")
    return dict(case, start=str(start.date()), end=str(end.date()))


def summary(series):
    clean = pd.DataFrame(series).query("clean")
    paired = clean.dropna(subset=["fixed_kwh"]) if "fixed_kwh" in clean else clean
    if paired.empty:
        paired = clean.drop(columns="fixed_kwh", errors="ignore")
    scores = {
        k: round(float((paired[k] - paired.actual).abs().mean()), 3)
        for k in ("forecast", "v3_kwh", "fixed_kwh")
        if k in paired and not paired.empty
    }
    return {
        "days": len(series),
        "clean_days": len(clean),
        "compared_days": len(paired),
        "v3_days": int(paired.v3_hours.gt(0).sum()) if "v3_hours" in paired else 0,
        "mae_kwh": scores,
        **suite.hourly_summary(pd.DataFrame(series)),
    }


def evaluate(case, report):
    case["compare_models"] = not case.get("fallback")
    with (
        suite.backtest.open_archive(Path(case["archive"])) as data,
        tempfile.TemporaryDirectory() as tmp,
    ):
        series, _ = suite.evaluate(case, data, Path(tmp) / "pv")
    stats = report[case["period"]] = summary(series)
    stats["method"] = "fallback" if case.get("fallback") else "v3"
    print(
        Path(case["archive"]).name,
        case["period"],
        f"{stats['compared_days']}/{stats['days']} days, V3 on {stats['v3_days']}",
        "MAE (kWh)",
        stats["mae_kwh"],
        stats["method"], stats.get("exact_hours"), "hours, MAE (kW)", stats.get("hourly_mae_kw"),
        "limited miss (kWh)", stats.get("limited_min_kwh"),
        flush=True,
    )
    return series


def run(inbox, days=40, keep=False):
    out = inbox / "pv-tests"
    out.mkdir(exist_ok=True)
    settings = out / "settings.json"
    config = json.loads(settings.read_text()) if settings.exists() else {}
    cases, rows, obsolete, report = [], [], [], {}
    for group in groups(discover(inbox)):
        latest = group[0]
        key = latest.station
        if any(c["station"] == key for c in cases):
            key += "-" + latest.digest.hex()[:8]
        try:
            case = make_case(latest, key, config.get(key, {}), days)
            series = evaluate(case, report)
        except ERRORS as exc:
            print("Skipped", latest.path.name, str(exc)[:100])
            continue
        cases.append(case)
        rows.extend(series)
        if len(group) > 1 and (report[key]["clean_days"] or report[key].get("exact_hours")):
            obsolete.append(group)
    # Optional local fixtures without a diagnostics header are read-only.
    for case in config.get("extra", []):
        series = evaluate(case, report)
        cases.append(case)
        rows.extend(series)
    if not cases:
        return []
    suite.validate(cases)
    (out / "cases.json").write_text(json.dumps(cases, indent=2))
    pd.DataFrame(rows).to_csv(out / "days.csv", index=False)
    (out / "summary.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    if not keep:
        for latest, *older in obsolete:
            if inspect_pack(latest.path).digest != latest.digest:
                raise ValueError("latest pack changed during evaluation")
            for old in older:
                if inspect_pack(old.path).digest != old.digest:
                    raise ValueError("old pack changed during evaluation")
                if old.path.is_dir():
                    shutil.rmtree(old.path)
                else:
                    old.path.unlink()
                print("Removed", old.path.name)
    return cases


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inbox", type=Path, nargs="?", default=Path("output"))
    parser.add_argument("--days", type=int, default=40)
    parser.add_argument("--keep", action="store_true", help="Retain superseded packs")
    args = parser.parse_args()
    if not run(args.inbox, args.days, args.keep):
        raise SystemExit("No usable station packs")
