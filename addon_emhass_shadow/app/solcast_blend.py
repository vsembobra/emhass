"""Solcast in the plan: a blend with our PV forecast, only once it is proven.

Solcast is optional. Without a key nothing here runs and the forecast is the
model's own. Before a full week a fixed half-blend can only lower estimates
after consistent gains on completed days. Once a week of measured hours
carries both, a weight w is chosen on the older
half of those days and checked on the newer half. Only a clear and steady
gain there puts ``(1 - w) * ours + w * Solcast`` into the plan; until then,
and whenever it stops helping, the forecast stays ours. An hour Solcast does
not cover (a failed download, the end of its horizon) is never changed.

Only clean measured hours count, the PV model's own targets: in a throttled
hour the measured PV says nothing about what the panels could give.
"""

from __future__ import annotations

from datetime import UTC, datetime

import learning
import numpy as np
import pandas as pd

W_GRID = (0.0, 0.25, 0.5, 0.75, 1.0)
MIN_DAYS = 7  # measured days with both forecasts before the first verdict
MIN_GAIN = 0.02  # P10/P50/P90 loss on the newer half must drop by at least 2 %
MIN_T = 2.0  # ... and steadily: mean per-day gain in standard errors
WINDOW_DAYS = learning.CHECK_WINDOW_DAYS
KEYS = learning.QUANTILE_KEYS


def fresh(block, issue):
    """Only recent downloads can contribute to a short-history decision."""
    if not block or not block.get("fetched_utc"):
        return False
    try:
        age = pd.Timestamp(issue) - pd.Timestamp(block["fetched_utc"])
    except (TypeError, ValueError):
        return False
    return pd.Timedelta(0) <= age <= pd.Timedelta(hours=12)


def blend(p10, p50, p90, block: dict | None, weight: float, *, early=False) -> tuple[np.ndarray, ...]:
    """The band moved towards Solcast by ``weight`` in the hours Solcast
    covers with all three quantiles; unchanged elsewhere."""
    ours = [np.asarray(v, dtype=float) for v in (p10, p50, p90)]
    if not block or not weight:
        return tuple(ours)
    try:
        theirs = [
            np.asarray([np.nan if v is None else v for v in block[key]], dtype=float)
            for key in KEYS
        ]
    except (KeyError, TypeError, ValueError):
        return tuple(ours)
    if any(len(v) != len(ours[0]) for v in theirs):
        return tuple(ours)
    covered = np.isfinite(np.vstack(theirs)).all(axis=0)
    covered &= (theirs[0] >= 0) & (theirs[0] <= theirs[1]) & (theirs[1] <= theirs[2])
    if early:
        theirs = [np.minimum(a, b) for a, b in zip(ours, theirs, strict=True)]
    return tuple(
        np.where(covered, (1.0 - weight) * a + weight * np.nan_to_num(b), a)
        for a, b in zip(ours, theirs, strict=True)
    )


def pairs(
    log: list[dict], actual: pd.Series, since: datetime, method: str = "model"
) -> pd.DataFrame:
    """Measured hours >= since that a run forecast both with Solcast and with
    our ``method`` (the model, or the fallback while it is learning: their
    errors differ, so each earns its own weight). Columns: start,
    ours_p10/p50/p90, solcast_p10/p50/p90, actual."""
    since = pd.Timestamp(since).tz_convert(UTC)
    frames = []
    for entry in log:
        block, pv = entry.get("solcast"), entry.get("pv") or {}
        if not block or pv.get("method") != method:
            continue
        starts = pd.DatetimeIndex(pd.to_datetime(entry["starts_utc"], utc=True))
        try:
            columns = {f"ours_{key}": np.asarray(pv[key], dtype=float) for key in KEYS}
            columns.update(
                {
                    f"solcast_{key}": np.asarray(
                        [np.nan if v is None else v for v in block[key]], dtype=float
                    )
                    for key in KEYS
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
        if any(len(v) != len(starts) for v in columns.values()):
            continue
        frame = pd.DataFrame({"start": starts, **columns})
        frame = frame[(frame["start"] >= since) & frame["start"].isin(actual.index)].dropna()
        if frame.empty:
            continue
        frame["actual"] = actual.reindex(pd.DatetimeIndex(frame["start"])).to_numpy()
        frame["fresh"] = fresh(block, entry["issue_utc"]) and not (entry.get("pv_trace") or {}).get("stale")
        frames.append(frame)
    if not frames:
        return pd.DataFrame(
            columns=["start", *(f"{s}_{k}" for s in ("ours", "solcast") for k in KEYS), "actual"]
        )
    return pd.concat(frames, ignore_index=True)


def _row_loss(rows: pd.DataFrame, weight: float) -> np.ndarray:
    """Mean P10/P50/P90 pinball loss of each row at this weight."""
    actual = rows["actual"].to_numpy(dtype=float)
    losses = [
        learning.pinball(
            actual, (1.0 - weight) * rows[f"ours_{key}"] + weight * rows[f"solcast_{key}"], level
        )
        for key, level in zip(KEYS, learning.QUANTILE_LEVELS, strict=True)
    ]
    return np.mean(np.vstack(losses), axis=0)


def _days(starts, tz) -> pd.DatetimeIndex:
    """The local day of each hour start: a solar day is one piece of evidence,
    and a UTC day would cut it in two far from Greenwich."""
    stamps = pd.DatetimeIndex(starts)
    return (stamps.tz_convert(tz) if tz is not None else stamps).normalize()


def _daily_t(diff: np.ndarray, starts, tz) -> float:
    """t value of the mean per-DAY difference. PV errors come in whole days
    (one missed cloud deck spoils ten hours at once), so hours of one day
    are not independent evidence: a test on hours switched on a Solcast that
    was worse in the long run in about one window in ten."""
    hourly = pd.Series(np.asarray(diff, dtype=float)).groupby(np.asarray(starts)).mean()
    daily = hourly.groupby(_days(hourly.index, tz)).mean()
    if len(daily) < 2:
        return 0.0
    mean, spread = float(daily.mean()), float(daily.std(ddof=1))
    if spread <= learning.EPS:
        return float(np.sign(mean)) * np.inf if abs(mean) > learning.EPS else 0.0
    return mean / (spread / np.sqrt(len(daily)))


def fit(rows: pd.DataFrame, tz=None, was_on: bool = False) -> dict:
    """The weight in force: chosen on the older half of the measured days,
    switched on only if it lowers the loss of the newer half by MIN_GAIN,
    steadily over the days. A blend already on (``was_on``) stays while it is
    not worse there: a borderline gain must not flip the forecast between
    two runs."""
    days = sorted(_days(rows["start"], tz).unique()) if len(rows) else []
    model = {
        "status": "collecting",
        "weight": 0.0,
        "days": len(days),
        "min_days": MIN_DAYS,
        "gain": None,
    }
    if len(days) < MIN_DAYS:
        return model
    newer = _days(rows["start"], tz) >= days[len(days) // 2]
    older_rows, newer_rows = rows[~newer], rows[newer]
    weight = min(W_GRID, key=lambda w: (float(np.mean(_row_loss(older_rows, w))), w))
    base = _row_loss(newer_rows, 0.0)
    better = base - _row_loss(newer_rows, weight)
    gain = float(np.mean(better)) / max(float(np.mean(base)), learning.EPS) if weight else 0.0
    t_value = _daily_t(better, newer_rows["start"], tz) if weight else 0.0
    on = weight > 0 and (gain >= 0 if was_on else gain >= MIN_GAIN and t_value >= MIN_T)
    return dict(
        model,
        status="on" if on else "off",
        weight=weight if on else 0.0,
        weight_tested=weight,
        gain=round(gain, 4),
        t=round(min(t_value, 99.0), 2),
    )


def early_trial(rows, tz):
    """A fixed one-sided blend must win on each of at least three days."""
    if rows.start.nunique() < 12:
        return None
    trial = rows.copy()
    for key in KEYS:
        trial[f"solcast_{key}"] = np.minimum(rows[f"ours_{key}"], rows[f"solcast_{key}"])
    mixed = (trial.ours_p50 + trial.solcast_p50) / 2
    # Score each run first, then give each measured hour one vote.
    losses = pd.DataFrame({
        "start": rows.start,
        "base": _row_loss(rows, 0.),
        "trial": _row_loss(trial, .5),
        "improvement": (rows.ours_p50 - rows.actual).abs() - (mixed - rows.actual).abs(),
    })
    hourly = losses.groupby("start").mean()
    daily = hourly.groupby(_days(hourly.index, tz)).mean()
    if len(daily) < 3 or (daily.improvement <= 0).any() or (daily.trial >= (1 - MIN_GAIN) * daily.base).any():
        return None
    return {"early": True, "status": "on", "weight": .5,
            "gain": round(float(1 - daily.trial.mean() / daily.base.mean()), 4)}


def learn(
    log: list[dict],
    audit: pd.DataFrame,
    now: datetime,
    method: str = "model",
    tz=None,
    was_on: bool = False,
) -> dict:
    """The blend in force for our ``method``, fitted on the last two weeks of
    clean measured hours; ``was_on``: it was in force for this method at the
    previous run."""
    actual = learning._utc_actual(learning.actual_series(audit, "pv"))
    now = pd.Timestamp(now).tz_convert(UTC)
    since = now - pd.Timedelta(days=WINDOW_DAYS)
    rows = pairs(log, actual.loc[actual.index < now.floor("h")], since, method)
    model = fit(rows, tz, was_on)
    if len(rows) and model["status"] == "collecting":
        today = now.tz_convert(tz or UTC).normalize()
        completed = rows[rows.fresh & (rows.start < today)]
        model.update(early_trial(completed, tz) or {})
    return model
