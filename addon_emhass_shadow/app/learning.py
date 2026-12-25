"""Self-correction between retrains: forecast log, online calibration, drift.

Every run appends the RAW model forecasts it issued (before any correction)
to an append-only log. Once their hours are observed, the issued-vs-actual
pairs of the last two weeks drive a daily correction of the next load
forecasts (PV has none: on live data it made the forecast worse):

* load P50 is shifted per local hour by the median residual (additive kW);
* the P10/P90 half-widths are scaled so that ~90 % of recent actuals sit
  above the corrected P10 and ~90 % below the corrected P90 — a rolling
  split-conformal recalibration that keeps the P10-P90 band near 80 %
  coverage as the site changes, without waiting for the next retrain.

Every estimate is shrunk towards "no correction" by its sample count, so a
handful of pairs barely moves the forecast. Corrections are always fitted on
raw model outputs, never on already corrected ones, so they cannot compound,
and only on outputs of the model version now in use: a retrained model has
its own errors, and inheriting the old model's correction would compensate
a bias it may no longer have (or double it).

The same pairs give a drift signal: a persistent bias or a collapsed band
over the last week marks the model as stale and lets the retrain run early.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import data_store
import numpy as np
import pandas as pd

LOG_RETENTION_DAYS = 45  # V3 requires 21 usable days even with gaps
CALIBRATION_WINDOW_DAYS = 14
DRIFT_WINDOW_DAYS = 7
MIN_PAIRS = 48  # below this the load calibration is the identity
HOUR_SHRINK = 10.0  # pairs per hour at which a per-hour shift is half-trusted
SCALE_SHRINK = 48.0  # pairs at which the band scale is half-trusted
SCALE_BOUNDS = (0.3, 4.0)
TARGET_ONE_SIDED = 0.9  # P10/P90 one-sided target -> 80 % central band
DRIFT_MIN_PAIRS = 72
DRIFT_MAX_REL_BIAS = 0.25
DRIFT_MIN_COVERAGE = 0.6
NIGHT_KW = 0.01
EPS = 1e-6
TARGETS = ("load", "pv")


# -- forecast log -------------------------------------------------------------


def append_forecast_log(path: Path, entry: dict, now: datetime | None = None) -> None:
    """Archive expired UTC days before atomically replacing the working log."""
    now = now or datetime.now(UTC)
    entries = read_forecast_log(path)
    cutoff = now - timedelta(days=LOG_RETENTION_DAYS)
    expired = {}
    fresh = []
    for row in entries:
        stamp = datetime.fromisoformat(row["issue_utc"])
        if stamp < cutoff:
            day = stamp.astimezone(UTC).date().isoformat()
            expired.setdefault(day, []).append(row)
        else:
            fresh.append(row)
    for day, rows in expired.items():
        dest = path.parent / "forecast_archive" / f"{day}.jsonl"
        # Idempotent if the process stops between the two atomic writes.
        by_issue = {r["issue_utc"]: r for r in read_forecast_log(dest)}
        by_issue.update({r["issue_utc"]: r for r in rows})
        _write_log(dest, by_issue.values())
    entries = fresh
    entries = [e for e in entries if e["issue_utc"] != entry["issue_utc"]]
    entries.append(entry)
    _write_log(path, entries)


def _write_log(path, entries):
    data_store.write_text(path, "".join(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n" for e in entries))


def read_forecast_log(path: Path) -> list[dict]:
    if not data_store.exists(path):
        return []
    entries = []
    for line in data_store.read_text(path).splitlines():
        if not line.strip():
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # a torn last line must not break the whole log
    return entries


@data_store.cached_file()
def forecast_snapshot(path: Path) -> list[dict]:
    """Read-only recent forecasts. Writers always read their own mutable log."""
    return read_forecast_log(path)


class ForecastHistory:
    """Bounded working set for charts and sequential history requests."""

    def __init__(self, root: Path):
        self.archive = root / "forecast_archive"
        self.recent = forecast_snapshot(root / "forecast_log.jsonl")
        self.paths = {p.name[:10]: p.with_suffix("") for p in self.archive.glob("????-??-??.jsonl.gz")}
        self.cache = {}

    def earliest(self):
        if self.paths:
            rows = read_forecast_log(self.paths[min(self.paths)])
            if rows:
                return rows[:1]
        return self.recent[:1]

    def for_day(self, day):
        start = day.tz_convert("UTC") - pd.Timedelta(hours=48)
        end = (day + pd.DateOffset(days=1)).tz_convert("UTC")
        dates = {d.date().isoformat() for d in pd.date_range(start.normalize(), end.normalize(), freq="D")}
        self.cache = {k: v for k, v in self.cache.items() if k in dates}
        for date in dates & self.paths.keys():
            if date not in self.cache:
                self.cache[date] = read_forecast_log(self.paths[date])
        by_issue = {e["issue_utc"]: e for rows in self.cache.values() for e in rows}
        by_issue.update({e["issue_utc"]: e for e in self.recent if e["issue_utc"][:10] in dates})
        return [by_issue[k] for k in sorted(by_issue)]


def bundle_version(directory: Path) -> str | None:
    """Short content hash of a saved model bundle: changes with every
    promoted retrain, stays put when the retrain kept the live model."""
    try:
        return hashlib.sha1((Path(directory) / "bundle.json").read_bytes()).hexdigest()[:12]
    except OSError:
        return None


def log_entry(
    issue: datetime,
    starts: pd.DatetimeIndex,
    load: tuple[list, list, list],
    load_method: str,
    pv: tuple[list, list, list],
    pv_method: str,
    reserve_kwh_by_hour: list[float] | None = None,
    versions: dict[str, str | None] | None = None,
    extras: dict | None = None,
) -> dict:
    """Serializable record of one run's RAW forecasts, model versions and reserve."""
    versions = versions or {}

    def block(values, method, version):
        p10, p50, p90 = values
        return {
            "method": method,
            "version": version,
            "p10": [round(float(v), 4) for v in p10],
            "p50": [round(float(v), 4) for v in p50],
            "p90": [round(float(v), 4) for v in p90],
        }

    entry = {
        "issue_utc": pd.Timestamp(issue).isoformat(),
        "starts_utc": [s.isoformat() for s in starts],
        "load": block(load, load_method, versions.get("load")),
        "pv": block(pv, pv_method, versions.get("pv")),
    }
    if reserve_kwh_by_hour is not None:
        entry["reserve_kwh_by_hour"] = [round(float(v), 4) for v in reserve_kwh_by_hour]
    entry.update(extras or {})
    return entry


# -- day-ahead lookup ---------------------------------------------------------

DAY_AHEAD_LEAD = timedelta(hours=24)


def day_ahead(entries: list[dict], hour: datetime) -> dict | None:
    """What the latest run at least a day before ``hour`` forecast for it.

    A forecast issued an hour ahead is nearly always close; the ones that
    decide the night charge are a day old, so that is where errors show.
    The plan's values (after self-correction) when logged, else the raw P50.
    """
    hour = pd.Timestamp(hour)
    key = hour.isoformat()
    best, index = None, None
    for entry in entries:
        issue = pd.Timestamp(entry["issue_utc"])
        if issue > hour - DAY_AHEAD_LEAD:
            continue
        if best is not None and issue <= pd.Timestamp(best["issue_utc"]):
            continue
        if key in entry.get("starts_utc", []):
            best, index = entry, entry["starts_utc"].index(key)
    if best is None:
        return None

    def p50(target: str) -> float:
        values = best.get(f"{target}_p50_used") or best[target]["p50"]
        return float(values[index])

    return {"issue_utc": best["issue_utc"], "pv_p50_kw": p50("pv"), "load_p50_kw": p50("load")}


# -- load targets ------------------------------------------------------------

WHOLE_HOUSE_RATIO = 0.95  # backup load / total load in normal operation
WHOLE_HOUSE_MIN_ROWS = 24


def whole_house_on_backup(audit: pd.DataFrame) -> bool:
    """Does the inverter's backup output carry (nearly) the whole house?

    Judged on grid-up hours only: there the backup and total load sensors
    both see normal consumption. On such sites an outage cuts nothing, so
    outage hours still show the real consumption. On partial-backup sites
    the unprotected loads go dark during an outage and those hours must stay
    out of the load model — a per-hour ratio cannot tell the two apart.
    """
    layout = audit.attrs.get("backup_layout", "auto")
    if layout != "auto":
        return layout == "whole"
    needed = ("load_kw", "critical_load_kw", "raw_grid_status")
    if any(column not in audit for column in needed):
        return False
    load = pd.to_numeric(audit["load_kw"], errors="coerce")
    critical = pd.to_numeric(audit["critical_load_kw"], errors="coerce")
    normal = (audit["raw_grid_status"] == "up") & (load > 0.1) & critical.notna()
    # A median alone misses an occasional boiler. Require repeated differences
    # above both normal CT offset and a tenth of the site load.
    if "load_filter" in audit:
        normal &= audit["load_filter"] != "inverter_set"
    gap = load[normal] - critical[normal]
    if ((gap > .2) & (gap > load[normal] * .1)).sum() >= 3:
        return False
    if int(normal.sum()) < WHOLE_HOUSE_MIN_ROWS:
        return False
    return float((critical[normal] / load[normal]).median()) >= WHOLE_HOUSE_RATIO


def pv_target_mask(audit: pd.DataFrame) -> pd.Series:
    """Hours usable as PV targets (training, metrics, correction).

    Clean hours, plus outage / low-voltage / unknown-grid hours whose PV was
    not sink-limited: off-grid the hybrid still feeds the house and the
    battery, so measured PV is the array's output. Dropping them (as before)
    threw away about half the daylight history on outage-heavy sites and
    cost ~20 % MAE in a walk-forward backtest.
    """
    if "pv_filter" not in audit:
        return pd.Series(False, index=audit.index)
    limited = audit.get("possible_pv_curtailment", pd.Series(False, index=audit.index))
    limited = limited.astype("boolean").fillna(False).astype(bool)
    return (audit["pv_filter"] == "keep") | ((audit["pv_filter"] == "grid_quality") & ~limited)


def load_target_mask(audit: pd.DataFrame) -> pd.Series:
    """Hours usable as load-model targets (training, metrics, correction).

    Clean hours always; hours excluded only for grid quality (outage or an
    unknown grid state) too when the whole house is on the backup output —
    with frequent outages that is a third of the history on some sites.
    """
    if "load_filter" not in audit:
        return pd.Series(False, index=audit.index)
    keep = audit["load_filter"] == "keep"
    if whole_house_on_backup(audit):
        load = pd.to_numeric(audit["load_kw"], errors="coerce")
        keep = keep | ((audit["load_filter"] == "grid_quality") & load.notna())
    return keep


# -- issued-vs-actual pairs ---------------------------------------------------


def actual_series(audit: pd.DataFrame, target: str) -> pd.Series:
    """Clean actuals in kW: the same quality filters the models train on."""
    if target == "load":
        if "load_kw" not in audit or "load_filter" not in audit:
            return pd.Series(dtype=float)
        field = "critical_load_kw" if audit.attrs.get("backup_layout") == "flexible" else "load_kw"
        if field not in audit:
            return pd.Series(index=audit.index, dtype=float)
        load = pd.to_numeric(audit[field], errors="coerce").where(load_target_mask(audit))
        if field == "critical_load_kw" and "backup_uncertain" in audit:
            load = load.mask(audit["backup_uncertain"].eq(True))
        return load.where(load >= 0) if field == "critical_load_kw" else load
    if any(c not in audit for c in ("pv_measured_kw", "pv_filter", "solar_elevation_deg")):
        return pd.Series(dtype=float)
    daylight = pd.to_numeric(audit["solar_elevation_deg"], errors="coerce") > 10
    return pd.to_numeric(audit["pv_measured_kw"], errors="coerce").where(
        pv_target_mask(audit) & daylight
    )


def forecast_pairs(
    log: list[dict],
    audit: pd.DataFrame,
    target: str,
    since: datetime,
    version: str | None = None,
) -> pd.DataFrame:
    """Issued model forecasts joined with actuals for hours >= since.

    Columns: issue, start, lead (1 = issue hour), p10, p50, p90, actual.
    Fallback (non-model) forecasts are skipped: correcting the model with the
    errors of a different method would teach it the wrong lesson. With
    ``version`` only forecasts of that model version count (entries logged
    before versions were recorded belong to an unknown model and are skipped).
    """
    columns = ["issue", "start", "lead", "p10", "p50", "p90", "actual"]
    actual = actual_series(audit, target).dropna()
    if actual.empty:
        return pd.DataFrame(columns=columns)
    actual.index = pd.DatetimeIndex(actual.index).tz_convert(UTC)
    since = pd.Timestamp(since).tz_convert(UTC)
    # Build a single table, retaining log order and every overlapping issue.
    rows = []
    for entry in log:
        block = entry.get(target) or {}
        if block.get("method") != "model":
            continue
        if version is not None and block.get("version") != version:
            continue
        issue = pd.Timestamp(entry["issue_utc"]).tz_convert(UTC)
        rows.extend(
            (issue, start, lo, mid, hi)
            for start, lo, mid, hi in zip(
                entry["starts_utc"], block["p10"], block["p50"], block["p90"], strict=True
            )
        )
    if not rows:
        return pd.DataFrame(columns=columns)
    pairs = pd.DataFrame(rows, columns=["issue", "start", "p10", "p50", "p90"])
    pairs["start"] = pd.to_datetime(pairs["start"], utc=True, format="mixed")
    starts = pairs["start"]
    pairs = pairs[(starts >= since) & starts.isin(actual.index)].copy()
    if pairs.empty:
        return pd.DataFrame(columns=columns)
    pairs["lead"] = ((pairs["start"] - pairs["issue"]) / pd.Timedelta(hours=1)).astype(int) + 1
    pairs["actual"] = actual.reindex(pd.DatetimeIndex(pairs["start"])).to_numpy()
    if target == "pv":
        pairs = pairs[(pairs["p50"] > NIGHT_KW) | (pairs["p90"] > NIGHT_KW)]
    return pairs[columns].reset_index(drop=True)


# -- calibration --------------------------------------------------------------


def _shrink(value: float, neutral: float, count: float, prior: float) -> float:
    weight = count / (count + prior) if count > 0 else 0.0
    return neutral + (value - neutral) * weight


def _coverage(actual, lower, upper) -> float | None:
    actual = np.asarray(actual, dtype=float)
    if not actual.size:
        return None
    return float(np.mean((actual >= lower) & (actual <= upper)))


@dataclass
class Calibration:
    """Per-hour load P50 shift (kW) plus P10/P90 band scales.

    Load only: on live data the same daily correction made the PV forecast
    worse (the PV model's own conformal offsets already set its band).
    """

    target: str
    pairs: int = 0
    hourly: list[float] = field(default_factory=list)  # +kW per local hour
    scale_lo: float = 1.0
    scale_hi: float = 1.0
    coverage_raw: float | None = None
    coverage_calibrated: float | None = None

    def __post_init__(self) -> None:
        if not self.hourly:
            self.hourly = [0.0] * 24

    @property
    def active(self) -> bool:
        return self.pairs >= MIN_PAIRS

    def apply(
        self, p10, p50, p90, starts: pd.DatetimeIndex, tz: ZoneInfo
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        p10 = np.asarray(p10, dtype=float)
        p50 = np.asarray(p50, dtype=float)
        p90 = np.asarray(p90, dtype=float)
        if not self.active:
            return p10, p50, p90
        hours = np.asarray(pd.DatetimeIndex(starts).tz_convert(tz).hour)
        mid = p50 + np.asarray(self.hourly, dtype=float)[hours]
        lo = p50 - p10
        hi = p90 - p50
        out = np.vstack(
            [
                mid - self.scale_lo * np.maximum(lo, 0.0),
                mid,
                mid + self.scale_hi * np.maximum(hi, 0.0),
            ]
        )
        out = np.sort(np.clip(out, 0.0, None), axis=0)
        return out[0], out[1], out[2]

    def to_dict(self) -> dict:
        data = asdict(self)
        data["hourly"] = [round(v, 4) for v in self.hourly]
        data["scale_lo"] = round(self.scale_lo, 3)
        data["scale_hi"] = round(self.scale_hi, 3)
        data["active"] = self.active
        data["min_pairs"] = MIN_PAIRS
        return data


def fit_calibration(pairs: pd.DataFrame, target: str, tz: ZoneInfo) -> Calibration:
    """Fit the per-hour correction and band scales from recent pairs."""
    # Evidence is counted in distinct actual hours: with a replan every two
    # hours the same hour is paired with ~12 forecasts, and counting rows made
    # one unusual day look like a week of evidence.
    starts = pd.DatetimeIndex(pairs["start"]) if len(pairs) else pd.DatetimeIndex([])
    calibration = Calibration(target=target, pairs=int(starts.nunique()))
    if calibration.pairs < MIN_PAIRS:
        return calibration
    actual = pairs["actual"].to_numpy(dtype=float)
    p10 = pairs["p10"].to_numpy(dtype=float)
    p50 = pairs["p50"].to_numpy(dtype=float)
    p90 = pairs["p90"].to_numpy(dtype=float)
    hours = np.asarray(pd.DatetimeIndex(pairs["start"]).tz_convert(tz).hour)
    calibration.coverage_raw = _coverage(actual, p10, p90)

    hourly = []
    for hour in range(24):
        mask = hours == hour
        count = int(mask.sum())
        seen = int(starts[mask].nunique()) if count else 0
        value = float(np.median(actual[mask] - p50[mask])) if count else 0.0
        hourly.append(_shrink(value, 0.0, seen, HOUR_SHRINK))
    calibration.hourly = hourly

    mid, lo, hi = p50 + np.asarray(hourly)[hours], p50 - p10, p90 - p50
    z_lo = (mid - actual) / np.maximum(lo, EPS)
    z_hi = (actual - mid) / np.maximum(hi, EPS)
    count = float(calibration.pairs)
    for side, z in (("scale_lo", z_lo), ("scale_hi", z_hi)):
        raw = float(np.clip(np.quantile(z, TARGET_ONE_SIDED), *SCALE_BOUNDS))
        setattr(calibration, side, _shrink(raw, 1.0, count, SCALE_SHRINK))

    c10, _, c90 = calibration.apply(p10, p50, p90, pd.DatetimeIndex(pairs["start"]), tz)
    calibration.coverage_calibrated = _coverage(actual, c10, c90)
    return calibration


# -- drift --------------------------------------------------------------------


def drift_status(pairs_by_target: dict[str, pd.DataFrame], now: datetime) -> dict:
    """Bias and band coverage of the RAW forecasts over the last week."""
    since = pd.Timestamp(now).tz_convert(UTC) - pd.Timedelta(days=DRIFT_WINDOW_DAYS)
    status: dict = {
        "checked_utc": pd.Timestamp(now).isoformat(),
        "drift": False,
        "reasons": [],
        "reasons_en": [],
    }
    for target, pairs in pairs_by_target.items():
        recent = pairs[pd.DatetimeIndex(pairs["start"]) >= since] if len(pairs) else pairs
        hours = int(pd.DatetimeIndex(recent["start"]).nunique()) if len(recent) else 0
        info: dict = {"pairs": hours}  # distinct actual hours, as in fit_calibration
        if hours >= DRIFT_MIN_PAIRS:
            actual = recent["actual"].to_numpy(dtype=float)
            p50 = recent["p50"].to_numpy(dtype=float)
            rel_bias = float((p50.mean() - actual.mean()) / max(actual.mean(), EPS))
            coverage = _coverage(actual, recent["p10"].to_numpy(), recent["p90"].to_numpy())
            info.update(rel_bias=round(rel_bias, 3), coverage=round(coverage, 3))
            if abs(rel_bias) > DRIFT_MAX_REL_BIAS:
                status["reasons"].append(f"{target}: смещение {rel_bias:+.0%}")
                status["reasons_en"].append(f"{target}: bias {rel_bias:+.0%}")
            if coverage < DRIFT_MIN_COVERAGE:
                status["reasons"].append(f"{target}: охват P10–P90 {coverage:.0%}")
                status["reasons_en"].append(f"{target}: P10–P90 coverage {coverage:.0%}")
        status[target] = info
    status["drift"] = bool(status["reasons"])
    return status


def self_correct(
    log: list[dict],
    audit: pd.DataFrame,
    tz: ZoneInfo,
    now: datetime,
    versions: dict[str, str | None] | None = None,
) -> tuple[dict[str, Calibration], dict]:
    """Load calibration plus the drift status of both targets, from one log read.

    ``versions`` maps each target to the live model version; its pairs alone
    are used, so a promoted retrain starts from no correction. Without it
    every model forecast counts (callers that do not track versions).
    """
    since = pd.Timestamp(now).tz_convert(UTC) - pd.Timedelta(days=CALIBRATION_WINDOW_DAYS)
    versions = versions or {}
    pairs = {
        target: forecast_pairs(log, audit, target, since, versions.get(target))
        for target in TARGETS
    }
    calibrations = {"load": fit_calibration(pairs["load"], "load", tz)}
    return calibrations, drift_status(pairs, now)


# -- nowcast: short-range PV correction from the latest measured hours -------
#
# The PV model's band is fitted on weeks of history: it cannot see a cloud
# deck the weather model missed today. The nowcast compares the
# latest complete daylight hours with what was forecast for them and scales
# the next hours by that ratio, fading linearly to no correction four hours
# after the measurement. It is measured at most once in four hours, so the
# routine replans in between keep the same measurement (still fading from
# when it was taken) and the plan does not chase every passing cloud. Hours
# where the inverter throttled PV for lack of a sink are never measured: their
# output is below what the array could give.

NOWCAST_HOURS = 4  # a measurement steers this many hours and is then renewed
NOWCAST_LOOKBACK_HOURS = 2  # latest complete hours compared
NOWCAST_MIN_EXPECTED_KWH = 0.2  # below this dawn noise would decide the ratio
NOWCAST_BOUNDS = (0.2, 1.5)


NOWCAST_FREE_KEYS = ("pv_p50_before_nowcast", "pv_p50_used")


def _forecast_before(
    log: list[dict], start: pd.Timestamp, keys: tuple[str, ...] = NOWCAST_FREE_KEYS
) -> float | None:
    """PV P50 of the latest run issued before ``start`` began.

    The first logged field of ``keys`` (by default the self-corrected value
    before any nowcast, so a new measurement never compounds an older one),
    else the raw P50 for entries older than those fields.
    """
    key = start.isoformat()
    best = None
    for entry in log:
        issue = pd.Timestamp(entry["issue_utc"]).tz_convert(UTC)
        if issue > start or key not in entry.get("starts_utc", []):
            continue
        if best is None or issue > best[0]:
            best = (issue, entry)
    if best is None:
        return None
    entry = best[1]
    index = entry["starts_utc"].index(key)
    values = next((entry[key] for key in keys if entry.get(key)), None) or (
        (entry.get("pv") or {}).get("p50") or []
    )
    return float(values[index]) if index < len(values) else None


def nowcast_measure(log: list[dict], audit: pd.DataFrame, now: datetime) -> dict | None:
    """Actual / forecast PV over the latest complete clean daylight hours."""
    actual = actual_series(audit, "pv").dropna()
    if actual.empty:
        return None
    actual.index = pd.DatetimeIndex(actual.index).tz_convert(UTC)
    hour = pd.Timestamp(now).tz_convert(UTC).floor("h")
    hours, measured, expected = [], 0.0, 0.0
    for back in range(NOWCAST_LOOKBACK_HOURS, 0, -1):
        start = hour - pd.Timedelta(hours=back)
        if start not in actual.index:
            continue
        forecast = _forecast_before(log, start)
        if forecast is None:
            continue
        hours.append(start.isoformat())
        measured += float(actual[start])
        expected += forecast
    if not hours or expected < NOWCAST_MIN_EXPECTED_KWH:
        return None
    ratio = float(np.clip(measured / expected, *NOWCAST_BOUNDS))
    return {
        "measured_utc": pd.Timestamp(now).tz_convert(UTC).isoformat(),
        "ratio": round(ratio, 4),
        "hours_utc": hours,
        "actual_kwh": round(measured, 3),
        "forecast_kwh": round(expected, 3),
    }


def nowcast_factors(nowcast: dict | None, starts: pd.DatetimeIndex) -> np.ndarray:
    """Per-hour PV factor: the ratio fading linearly over NOWCAST_HOURS."""
    starts = pd.DatetimeIndex(starts).tz_convert(UTC)
    if not nowcast:
        return np.ones(len(starts))
    base = pd.Timestamp(nowcast["measured_utc"]).tz_convert(UTC).floor("h")
    lead = np.asarray((starts - base) / pd.Timedelta(hours=1), dtype=float)
    weight = np.clip(1.0 - lead / NOWCAST_HOURS, 0.0, 1.0)
    weight[lead < 0] = 0.0
    return 1.0 + (float(nowcast["ratio"]) - 1.0) * weight


def apply_nowcast(
    nowcast: dict | None, p10, p50, p90, starts: pd.DatetimeIndex
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Scale the whole P10/P50/P90 band of the near hours by the nowcast."""
    factor = nowcast_factors(nowcast, starts)
    return tuple(np.clip(np.asarray(v, dtype=float) * factor, 0.0, None) for v in (p10, p50, p90))


def nowcast_state(
    path: Path, log: list[dict], audit: pd.DataFrame, now: datetime
) -> dict | None:
    """The nowcast in force: the stored one while under four hours old, else a
    fresh measurement (stored). None when neither is available; a failed
    measurement is not stored, so the next run tries again."""
    now_utc = pd.Timestamp(now).tz_convert(UTC)
    try:
        stored = json.loads(Path(path).read_text(encoding="utf-8"))
        age = now_utc - pd.Timestamp(stored["measured_utc"]).tz_convert(UTC)
        if pd.Timedelta(0) <= age < pd.Timedelta(hours=NOWCAST_HOURS):
            return stored
    except (OSError, ValueError, KeyError, TypeError):
        pass
    fresh = nowcast_measure(log, audit, now)
    if fresh is not None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(fresh, ensure_ascii=False), encoding="utf-8")
    return fresh


# -- stage checks: each PV correction against the forecast it received --------
#
# The corrections above (and the snow closure, and the ensemble widening) are
# each meant to make the forecast better; nothing guaranteed it. Every run now
# logs, per stage, the band the stage produced from the band it received
# ("pv_stages"), also while the stage is switched off. Once the hours are
# measured, the two are compared with the quantile (pinball) loss of P10/P50/
# P90 over the last two weeks, on the hours the stage changed. A stage that
# made the forecast clearly and steadily worse (more than 2 %, and the mean
# per-hour loss at least two standard errors above zero, so one bad day does
# not switch off a useful correction) is switched off; its logged shadow keeps
# being judged, and it comes back once it would not have been worse. With too
# little evidence the previous decision stands (on, initially).

STAGES = ("solcast", "ensemble", "snow", "nowcast")  # order of application
CHECKED_STAGES = ("snow", "nowcast")  # Solcast and the ensemble judge themselves
CHECK_WINDOW_DAYS = 14
CHECK_MIN_HOURS = 24  # distinct measured hours the stage changed
CHECK_MIN_DAYS = 3
CHECK_OFF_ABOVE = 0.02  # a stage in use goes off when its loss is >2 % higher
CHECK_ON_BELOW = 0.0  # a switched-off stage returns when it is no worse
STEADY_T = 2.0  # standard errors of the per-hour mean that make a change steady
STAGE_CHANGED_KW = 1e-3
QUANTILE_KEYS = ("p10", "p50", "p90")
QUANTILE_LEVELS = (0.1, 0.5, 0.9)
SNOW_COVER_FILTER = "snow_cover"  # snow.FILTER (snow imports this module)


def record_stage(stages: dict, name: str, on: bool, before, after) -> tuple:
    """Log what a stage made of its input band; return the band in force.

    The produced band is logged only where it differs from the input, so an
    idle stage costs one flag. ``after`` is returned when the stage is on.
    """
    before = tuple(np.asarray(v, dtype=float) for v in before)
    after = tuple(np.asarray(v, dtype=float) for v in after)
    record: dict = {"on": bool(on)}
    if any(np.max(np.abs(a - b), initial=0.0) > STAGE_CHANGED_KW for a, b in zip(after, before, strict=True)):
        record.update({key: [round(float(x), 3) for x in v] for key, v in zip(QUANTILE_KEYS, after, strict=True)})
    stages[name] = record
    return after if on else before


def stage_actual(audit: pd.DataFrame) -> pd.Series:
    """Measured PV for judging stages: the PV targets plus snow-covered hours,
    which leave the targets but are exactly what the snow closure is for."""
    if any(c not in audit for c in ("pv_measured_kw", "pv_filter", "solar_elevation_deg")):
        return pd.Series(dtype=float)
    daylight = pd.to_numeric(audit["solar_elevation_deg"], errors="coerce") > 10
    usable = pv_target_mask(audit) | (audit["pv_filter"] == SNOW_COVER_FILTER)
    return pd.to_numeric(audit["pv_measured_kw"], errors="coerce").where(usable & daylight)


def stage_pairs(
    log: list[dict], actual: pd.Series, stage: str, since: datetime, changed_only: bool = True
) -> pd.DataFrame:
    """Measured hours >= since with the band a stage received and produced.

    ``actual``: measured kW indexed by UTC hour start, without gaps. Columns:
    start, before_p10/p50/p90, after_p10/p50/p90, actual, spread (the logged
    ensemble spread, NaN where none). The input of a stage is rebuilt by
    walking the logged stages before it, applying only those that were on.
    """
    since = pd.Timestamp(since).tz_convert(UTC)
    frames = []
    for entry in log:
        stages = entry.get("pv_stages")
        if not stages or stage not in stages:
            continue
        starts = pd.DatetimeIndex(pd.to_datetime(entry["starts_utc"], utc=True))
        try:
            band = [np.asarray(entry["pv"][key], dtype=float) for key in QUANTILE_KEYS]
        except (KeyError, TypeError):
            continue
        if any(len(v) != len(starts) for v in band):
            continue
        candidate = band
        for name in STAGES:
            record = stages.get(name)
            if record is None:
                continue
            candidate = [
                np.asarray(record[key], dtype=float) if key in record else band[i]
                for i, key in enumerate(QUANTILE_KEYS)
            ]
            if name == stage:
                break
            if record.get("on"):
                band = candidate
        if any(len(v) != len(starts) for v in candidate):
            continue
        spread = entry.get("pv_ensemble_spread")
        spread = (
            np.asarray([np.nan if v is None else v for v in spread], dtype=float)
            if spread and len(spread) == len(starts)
            else np.full(len(starts), np.nan)
        )
        frame = pd.DataFrame(
            {
                "start": starts,
                **{f"before_{key}": band[i] for i, key in enumerate(QUANTILE_KEYS)},
                **{f"after_{key}": candidate[i] for i, key in enumerate(QUANTILE_KEYS)},
                "spread": spread,
            }
        )
        keep = (frame["start"] >= since) & frame["start"].isin(actual.index)
        if changed_only:
            diff = np.max(np.abs(np.vstack(candidate) - np.vstack(band)), axis=0)
            keep &= diff > STAGE_CHANGED_KW
        frame = frame[keep]
        if frame.empty:
            continue
        frame["actual"] = actual.reindex(pd.DatetimeIndex(frame["start"])).to_numpy()
        frames.append(frame)
    columns = [
        "start",
        *(f"before_{key}" for key in QUANTILE_KEYS),
        *(f"after_{key}" for key in QUANTILE_KEYS),
        "spread",
        "actual",
    ]
    if not frames:
        return pd.DataFrame(columns=columns)
    return pd.concat(frames, ignore_index=True)[columns]


def pinball(actual, forecast, level: float) -> np.ndarray:
    """Quantile loss of one quantile forecast, per row."""
    diff = np.asarray(actual, dtype=float) - np.asarray(forecast, dtype=float)
    return np.maximum(level * diff, (level - 1.0) * diff)


def steady_t(diff: np.ndarray, starts) -> float:
    """t value of the mean per-hour difference (rows of one hour averaged
    first: an hour is paired with the forecasts of several runs)."""
    hourly = pd.Series(np.asarray(diff, dtype=float)).groupby(np.asarray(starts)).mean()
    if len(hourly) < 2:
        return 0.0
    mean, spread = float(hourly.mean()), float(hourly.std(ddof=1))
    if spread <= EPS:
        return float(np.sign(mean)) * np.inf if abs(mean) > EPS else 0.0
    return mean / (spread / np.sqrt(len(hourly)))


def row_band_loss(pairs: pd.DataFrame, side: str) -> np.ndarray:
    """Mean P10/P50/P90 pinball loss of each row of the ``before``/``after`` band."""
    actual = pairs["actual"].to_numpy(dtype=float)
    losses = [
        pinball(actual, pairs[f"{side}_{key}"], level)
        for key, level in zip(QUANTILE_KEYS, QUANTILE_LEVELS, strict=True)
    ]
    return np.mean(np.vstack(losses), axis=0)


def _utc_actual(series: pd.Series) -> pd.Series:
    series = series.dropna()
    series.index = pd.DatetimeIndex(series.index).tz_convert(UTC)
    return series


def stage_checks(log: list[dict], audit: pd.DataFrame, now: datetime, previous: dict | None) -> dict:
    """On/off and evidence for every checked stage (see the section comment)."""
    previous = previous or {}
    # Snow-covered hours judge the snow closure only: the other stages
    # cannot know about snow, and those hours say nothing about them.
    with_snow = _utc_actual(stage_actual(audit))
    targets = _utc_actual(actual_series(audit, "pv"))
    since = pd.Timestamp(now).tz_convert(UTC) - pd.Timedelta(days=CHECK_WINDOW_DAYS)
    checks = {}
    for name in CHECKED_STAGES:
        was_on = bool((previous.get(name) or {}).get("on", True))
        pairs = stage_pairs(log, with_snow if name == "snow" else targets, name, since)
        starts = pd.DatetimeIndex(pairs["start"]) if len(pairs) else pd.DatetimeIndex([], tz=UTC)
        info = {
            "on": was_on,
            "status": "collecting",
            "hours": int(starts.nunique()),
            "days": int(starts.normalize().nunique()),
        }
        if info["hours"] >= CHECK_MIN_HOURS and info["days"] >= CHECK_MIN_DAYS:
            rows_before, rows_after = row_band_loss(pairs, "before"), row_band_loss(pairs, "after")
            before, after = float(rows_before.mean()), float(rows_after.mean())
            change = after / max(before, EPS) - 1.0
            if was_on:
                worse = steady_t(rows_after - rows_before, pairs["start"])
                on = not (change > CHECK_OFF_ABOVE and worse >= STEADY_T)
            else:
                on = change <= CHECK_ON_BELOW
            info.update(
                on=on,
                status="helps" if change <= 0 else ("neutral" if on else "harms"),
                change=round(change, 4),
                loss_before=round(before, 4),
                loss_after=round(after, 4),
            )
        checks[name] = info
    return checks
