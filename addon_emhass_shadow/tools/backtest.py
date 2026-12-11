"""PV forecast backtest on a Solar Reserve diagnostics archive.

For each of the last N weeks the PV model is trained the way the add-on's
retrain does, on the hours before that week only, and forecasts the week
from the day-ahead weather archived at the time (``*_previous_day1``). The
week is then scored against the measured PV:

* hourly: MAE, bias and pinball loss of P10/P50/P90, and how often the
  measured value fell inside P10-P90, on clean hours only (measured, not
  throttled: the same rule the retrain trains on);
* daily: forecast against measured kWh over whole local days.

``--baseline REV`` replays another git revision's add-on code on the very
same weeks in a separate process (its files are exported with ``git
archive``), so a change is judged as before -> after. The ``logged`` rows
score what the add-on actually issued the evening before each day (forecast
log, last 21 days; after the self-correction and the other stages, which a
replay does not run).

The archive holds the site's data: keep it and the output out of commits
and public reports. The report itself carries no coordinates.

Usage (from the repository root):
    python addon_emhass_shadow/tools/backtest.py ARCHIVE.zip [--windows 4] [--days 7]
        [--baseline origin/master~1] [--json result.json]
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

ADDON = Path(__file__).resolve().parent.parent
REPO = ADDON.parent
HOUR = pd.Timedelta(hours=1)
QUANTILES = {"p10": 0.1, "p50": 0.5, "p90": 0.9}


# -- archive ------------------------------------------------------------------


@contextlib.contextmanager
def open_archive(path: Path):
    """The archive's data folder: a diagnostics ZIP unpacked to a temporary
    folder (removed afterwards), or a folder as it is (its ``data/`` if any)."""
    path = Path(path)
    if path.is_dir():
        yield path / "data" if (path / "data").is_dir() else path
        return
    with tempfile.TemporaryDirectory(prefix="backtest-") as tmp:
        root = Path(tmp).resolve()
        with zipfile.ZipFile(path) as archive:
            for member in archive.infolist():
                target = (root / member.filename).resolve()
                if root not in target.parents and target != root:
                    raise ValueError(f"unsafe path in archive: {member.filename}")
            archive.extractall(root)
        data = root / "data"
        yield data if data.is_dir() else root


# -- windows and scores ---------------------------------------------------------


def windows(last_hour: pd.Timestamp, tz: str, n: int, days: int) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """The last ``n`` runs of ``days`` whole local days before the day of
    ``last_hour`` is over (a partial last day is not scored), oldest first,
    as UTC bounds. Days step on the calendar, never by 24 h (DST)."""
    after = (last_hour + HOUR).tz_convert(tz)
    end = pd.Timestamp(after.date()).tz_localize(tz, nonexistent="shift_forward", ambiguous=False)
    out = []
    for k in range(n, 0, -1):
        start = end - pd.DateOffset(days=k * days)
        stop = end - pd.DateOffset(days=(k - 1) * days)
        out.append((start.tz_convert("UTC"), stop.tz_convert("UTC")))
    return out


def _pinball(actual: np.ndarray, forecast: np.ndarray, q: float) -> float:
    diff = actual - forecast
    return float(np.mean(np.maximum(q * diff, (q - 1) * diff)))


def score(frame: pd.DataFrame, tz: str) -> dict:
    """Hourly and daily scores of ``frame`` (columns actual, p10, p50, p90,
    exact, throttled; hourly UTC index). Empty parts are None, never an error.

    A throttled hour measured less than the panels could give (battery full,
    curtailment): a forecast of the potential looks too high there, so kWh
    are also scored over clean days, those without one."""
    frame = frame.astype(dict.fromkeys(("actual", "p10", "p50", "p90"), float))
    exact = frame["exact"].astype(bool) & frame["actual"].notna() & frame["p50"].notna()
    clean = frame[exact]
    out: dict = {
        "hours": int(len(clean)),
        "throttled_hours": int((frame["throttled"].astype(bool) & frame["actual"].notna()).sum()),
        "mae_kw": None,
        "bias_kw": None,
        "pinball": None,
        "coverage_pct": None,
    }
    if len(clean):
        y = clean["actual"].to_numpy()
        out["mae_kw"] = round(float(np.mean(np.abs(clean["p50"].to_numpy() - y))), 3)
        out["bias_kw"] = round(float(np.mean(clean["p50"].to_numpy() - y)), 3)
        out["pinball"] = round(
            float(np.mean([_pinball(y, clean[q].to_numpy(), v) for q, v in QUANTILES.items()])), 4
        )
        inside = (y >= clean["p10"].to_numpy() - 1e-9) & (y <= clean["p90"].to_numpy() + 1e-9)
        out["coverage_pct"] = round(float(100 * inside.mean()), 1)
    # Whole local days: every hour of the day measured and forecast.
    local = pd.Series(frame.index.tz_convert(tz).date, index=frame.index)
    full_day = frame.groupby(local).apply(
        lambda d: len(d) >= 23 and d["actual"].notna().all() and d["p50"].notna().all()
    )
    days = [d for d, ok in full_day.items() if ok] if len(frame) else []
    throttled = frame["throttled"].astype(bool).groupby(local).any() if len(frame) else pd.Series(dtype=bool)
    clean = [d for d in days if not throttled.get(d, False)]
    for prefix, chosen in (("", days), ("clean_", clean)):
        sums = frame[local.isin(chosen)].groupby(local[local.isin(chosen)])[["actual", "p50"]].sum()
        out[f"{prefix}days"] = len(chosen)
        out[f"{prefix}forecast_kwh"] = round(float(sums["p50"].sum()), 1) if chosen else None
        out[f"{prefix}actual_kwh"] = round(float(sums["actual"].sum()), 1) if chosen else None
        out[f"{prefix}daily_mae_kwh"] = (
            round(float((sums["p50"] - sums["actual"]).abs().mean()), 2) if chosen else None
        )
    return out


# -- the add-on code under test -----------------------------------------------------


def load_modules(app_root: Path) -> SimpleNamespace:
    """The add-on modules of ``app_root`` (an ``addon_emhass_shadow`` folder)."""
    for sub in ("src", "app"):
        path = str(Path(app_root) / sub)
        if path not in sys.path:
            sys.path.insert(0, path)
    names = ("data_store", "discovery", "learning", "pipeline", "retrain", "charts", "weather_models")
    modules = {name: importlib.import_module(name) for name in names}
    try:
        modules["hardware"] = importlib.import_module("hardware")
    except ImportError:
        modules["hardware"] = None
    modules["pv"] = importlib.import_module("emhass.pv_quantiles")
    return SimpleNamespace(**modules)


def _point_at(m: SimpleNamespace, data: Path) -> None:
    for module in (m.pipeline, m.retrain, m.learning, m.charts, m.discovery):
        if hasattr(module, "DATA"):
            module.DATA = data


def _site(m: SimpleNamespace, data: Path) -> tuple[dict, str]:
    """The site the add-on's retrain builds (retrain.retrain_if_due)."""
    opts = m.discovery.load_options(data)
    if m.hardware is not None and hasattr(m.hardware, "effective_options"):
        opts = m.hardware.effective_options(opts, m.hardware.load(data))[0]
    model = m.weather_models.selected(opts)
    site = {
        "latitude": opts["latitude"],
        "longitude": opts["longitude"],
        "panel_kwp": opts.get("panel_kwp", 7.0),
        "panel_tilt_deg": opts.get("panel_tilt_deg", 26.0),
        "panel_azimuth_deg": opts.get("panel_azimuth_deg", 195.0),
        "extra_pv_arrays": opts.get("extra_pv_arrays") or [],
        "extra_inverters": opts.get("extra_inverters") or [],
        "max_charge_kw": opts.get("max_charge_kw"),
        "time_zone": opts.get("time_zone"),
        "load_holidays": opts.get("load_holidays", ""),
        "open_meteo_model": model,
    }
    return site, opts.get("time_zone") or "UTC"


def _weather(m: SimpleNamespace, data: Path) -> pd.DataFrame:
    """The archived day-ahead weather history (no download)."""
    path = data / "weather_previous_day1.jsonl"
    scoped = getattr(m.weather_models, "scoped", None)
    from_data = getattr(m.weather_models, "from_data", None)
    if scoped and from_data:
        path = scoped(path, from_data(data))
    frame = m.data_store.read_frame(path)
    frame["start_utc"] = pd.to_datetime(frame["start_utc"], utc=True, format="mixed")
    frame = frame.set_index("start_utc").sort_index()
    return frame[~frame.index.duplicated(keep="last")]


def _train(m: SimpleNamespace, audit: pd.DataFrame, site: dict, weather: pd.DataFrame):
    """A PV bundle built by the retrain on ``audit`` alone, from scratch."""
    keep = m.retrain.MODELS, m.retrain._try_load
    with tempfile.TemporaryDirectory(prefix="backtest-models-") as tmp:
        m.retrain.MODELS = Path(tmp)
        m.retrain._try_load = lambda loader, path: None
        try:
            m.retrain._retrain_pv(audit, site, weather)
            folder = Path(tmp)
            scoped = getattr(m.weather_models, "scoped", None)
            if scoped:
                folder = scoped(folder, m.weather_models.selected(site))
            return m.pv.PvQuantileBundle.load(folder / m.pipeline.PV_MODEL)
        finally:
            m.retrain.MODELS, m.retrain._try_load = keep


def predict(m: SimpleNamespace, data: Path, wins) -> dict[int, pd.DataFrame | str]:
    """Hourly P10/P50/P90 per window (or the error that stopped it)."""
    _point_at(m, data)
    audit = m.pipeline._read_audit()
    site, _ = _site(m, data)
    weather = _weather(m, data)
    out: dict[int, pd.DataFrame | str] = {}
    for i, (start, end) in enumerate(wins):
        try:
            bundle = _train(m, audit.loc[: start - HOUR], site, weather)
            hours = pd.date_range(start, end, freq="h", inclusive="left")
            frame = m.pipeline.pv_weather_frame(bundle.geometry, weather, hours, "_previous_day1")
            prediction = bundle.predict(frame)
            # The archived day-ahead weather trails the audit by a day or two;
            # without it the model has nothing to forecast from. Radiation
            # stamped H+1 is the mean over the hour starting at H.
            known = weather["shortwave_radiation_previous_day1"].reindex(hours + HOUR).notna().to_numpy()
            out[i] = pd.DataFrame(
                {q: np.where(known, prediction[f"pv_{q}_kw"].to_numpy(dtype=float), np.nan) for q in QUANTILES},
                index=hours,
            )
        except Exception as error:  # a window too early to train on, an old API
            out[i] = f"{type(error).__name__}: {error}"
    return out


def _logged(m: SimpleNamespace, data: Path, start, end, tz: str) -> pd.DataFrame:
    """What the add-on issued the evening before each local day (forecast log)."""
    entries = m.learning.read_forecast_log(data / "forecast_log.jsonl")
    hours = pd.date_range(start, end, freq="h", inclusive="left")
    frame = pd.DataFrame(index=hours, columns=list(QUANTILES), dtype=float)
    if not entries:
        return frame
    for hour in hours:
        local = hour.tz_convert(tz)
        midnight = pd.Timestamp(local.date()).tz_localize(tz, nonexistent="shift_forward", ambiguous=False)
        found = m.charts._forecast(entries, hour, before=midnight.tz_convert("UTC"))
        if found:
            frame.loc[hour] = [found[q] for q in QUANTILES]
    return frame


# -- baseline in a separate process -------------------------------------------------------


def _export_revision(rev: str, into: Path) -> Path:
    """The add-on folder of git revision ``rev``, exported (no checkout)."""
    blob = subprocess.run(
        ["git", "-C", str(REPO), "archive", "--format=tar", rev, "addon_emhass_shadow/app", "addon_emhass_shadow/src"],
        check=True,
        capture_output=True,
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(blob)) as tar:
        tar.extractall(into, filter="data")
    return into / "addon_emhass_shadow"


def _baseline(rev: str, data: Path, wins) -> dict[int, pd.DataFrame | str]:
    with tempfile.TemporaryDirectory(prefix="backtest-rev-") as tmp:
        app_root = _export_revision(rev, Path(tmp))
        out_path = Path(tmp) / "predictions.json"
        spans = [[s.isoformat(), e.isoformat()] for s, e in wins]
        subprocess.run(
            [sys.executable, "-I", __file__, str(data), "--app", str(app_root),
             "--predict-only", str(out_path), "--spans", json.dumps(spans)],
            check=True,
        )
        raw = json.loads(out_path.read_text())
    out: dict[int, pd.DataFrame | str] = {}
    for key, value in raw.items():
        if isinstance(value, str):
            out[int(key)] = value
        else:
            index = pd.DatetimeIndex(pd.to_datetime(value["index"], utc=True))
            out[int(key)] = pd.DataFrame({q: value[q] for q in QUANTILES}, index=index)
    return out


# -- the run ------------------------------------------------------------------------


def run(data: Path, n_windows: int = 4, days: int = 7, baseline: str | None = None) -> dict:
    m = load_modules(ADDON)
    _point_at(m, data)
    audit = m.pipeline._read_audit()
    site, tz = _site(m, data)
    wins = windows(audit.index[-1], tz, n_windows, days)
    actual = pd.to_numeric(audit["pv_measured_kw"], errors="coerce")
    # Clean hours: what the retrain takes as an exact target.
    limited = m.pipeline.pv_sink_limited_mask(audit, site.get("max_charge_kw"))
    exact = m.learning.pv_target_mask(audit) & ~limited
    throttled = limited | (audit["pv_filter"] == "possible_curtailment")
    sources = {"replay": predict(m, data, wins)}
    if baseline:
        sources["baseline"] = _baseline(baseline, data, wins)
    result: dict = {"time_zone": tz, "baseline_rev": baseline, "windows": [], "total": {}}
    pooled: dict[str, list[pd.DataFrame]] = {}
    for i, (start, end) in enumerate(wins):
        hours = pd.date_range(start, end, freq="h", inclusive="left")
        base = pd.DataFrame(
            {
                "actual": actual.reindex(hours).to_numpy(),
                "exact": exact.reindex(hours).fillna(False).to_numpy(),
                "throttled": throttled.reindex(hours).fillna(False).to_numpy(),
            },
            index=hours,
        )
        row = {"start_utc": start.isoformat(), "end_utc": end.isoformat()}
        per = {name: preds[i] for name, preds in sources.items()}
        per["logged"] = _logged(m, data, start, end, tz)
        for name, pred in per.items():
            if isinstance(pred, str):
                row[name] = {"error": pred}
                continue
            frame = base.join(pred.reindex(hours))
            row[name] = score(frame, tz)
            pooled.setdefault(name, []).append(frame)
        result["windows"].append(row)
    for name, frames in pooled.items():
        result["total"][name] = score(pd.concat(frames), tz)
    return result


def report(result: dict) -> str:
    """A plain table: one row per window and source, then the totals."""
    cols = ("days", "daily_mae_kwh", "clean_days", "clean_forecast_kwh", "clean_actual_kwh",
            "clean_daily_mae_kwh", "throttled_hours", "hours", "mae_kw", "bias_kw", "coverage_pct", "pinball")
    head = f"{'window':<23} {'source':<9} " + " ".join(f"{c:>13}" for c in cols)
    lines = [head, "-" * len(head)]
    tz = result["time_zone"]

    def fmt(v):
        return "—" if v is None else str(v)

    blocks = [
        (
            pd.Timestamp(w["start_utc"]).tz_convert(tz).strftime("%Y-%m-%d")
            + " … "
            + (pd.Timestamp(w["end_utc"]).tz_convert(tz) - pd.Timedelta(days=1)).strftime("%m-%d"),
            w,
        )
        for w in result["windows"]
    ] + [("TOTAL", result["total"])]
    for label, block in blocks:
        for name in ("baseline", "replay", "logged"):
            if name not in block:
                continue
            s = block[name]
            if "error" in s:
                lines.append(f"{label:<23} {name:<9} error: {s['error'][:90]}")
            else:
                lines.append(f"{label:<23} {name:<9} " + " ".join(f"{fmt(s.get(c)):>13}" for c in cols))
    lines.append("")
    lines.append(
        "replay: this code trained on the hours before each window; baseline: the same for "
        f"{result['baseline_rev'] or '—'}; logged: what the add-on issued the evening before. "
        "Hourly scores on clean (unthrottled, measured) hours; kWh over whole local days, "
        "clean_* over days without a throttled hour (where measured = what the panels could give)."
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("archive", type=Path, help="diagnostics ZIP or its unpacked folder")
    parser.add_argument("--windows", type=int, default=4)
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--baseline", help="git revision to compare against, e.g. HEAD~1")
    parser.add_argument("--json", type=Path, help="also write the full result here")
    parser.add_argument("--app", type=Path, help=argparse.SUPPRESS)  # predict-only: code under test
    parser.add_argument("--predict-only", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--spans", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.predict_only:
        m = load_modules(args.app)
        wins = [(pd.Timestamp(s), pd.Timestamp(e)) for s, e in json.loads(args.spans)]
        preds = predict(m, args.archive, wins)
        args.predict_only.write_text(
            json.dumps(
                {
                    str(i): p if isinstance(p, str) else {
                        "index": [t.isoformat() for t in p.index],
                        **{q: [None if np.isnan(v) else v for v in p[q].to_numpy()] for q in QUANTILES},
                    }
                    for i, p in preds.items()
                }
            )
        )
        return 0
    with open_archive(args.archive) as data:
        result = run(data, args.windows, args.days, args.baseline)
    print(report(result))
    if args.json:
        args.json.write_text(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
