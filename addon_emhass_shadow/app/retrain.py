"""Periodic self-retraining of the quantile models inside the add-on.

Runs on the data the add-on collects itself: the hourly audit (load and PV
actuals plus quality filters) and the Open-Meteo previous-runs history
(day-ahead weather as it was predicted, matching the inference contract and
avoiding reanalysis leakage).

Champion/challenger: the challenger is fitted on everything before a fresh
holdout (the last 14 days, or the hours since the live model was trained)
and scored against the live model on that holdout. It is promoted only when
it scores no worse; the promoted model is then refitted on ALL history with
recency weights (60-day half-life) and keeps the challenger's out-of-sample
calibration offsets. The saved bundle is smoke-tested and swapped in
atomically (previous version kept as <name>.prev). Failures never touch the
running models: the daily plan keeps using the last good bundle and the
status records what happened. A drift flag from the daily self-correction
lets the retrain run before its interval.
"""

import json
import math
import os
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import data_store
import discovery
import hardware
import learning
import mppt
import numpy as np
import pandas as pd
import pipeline
import pv_lab
import pv_periods
import tilt
import weather_models

from emhass.load_quantiles import (
    QUANTILE_LABELS,
    QUANTILES,
    LoadFeatureConfig,
    LoadQuantileBundle,
    pinball_loss,
)
from emhass.pv_quantiles import (
    TARGET_METHOD,
    PvArrays,
    PvGeometry,
    PvQuantileBundle,
    clear_sky_power_kw,
)

DATA = Path(os.environ.get("EMHASS_SHADOW_DATA", "/data"))
SHARE = Path(os.environ.get("EMHASS_SHADOW_SHARE", "/share/emhass_shadow"))
STATE = DATA / "retrain_state.json"
WEATHER_HIST = DATA / "weather_previous_day1.jsonl"
MODELS = DATA / "models"

CALIBRATION_DAYS = 14
FETCH_CHUNK_DAYS = 30

WEATHER_VARIABLES = (
    "shortwave_radiation_previous_day1",
    "direct_normal_irradiance_previous_day1",
    "diffuse_radiation_previous_day1",
    "cloud_cover_previous_day1",
    "temperature_2m_previous_day1",
)


def _load_state(model: str | None = None) -> dict:
    path = weather_models.scoped(STATE, model or weather_models.from_data(DATA))
    if data_store.exists(path):
        try:
            return data_store.read_json(path)
        except (OSError, json.JSONDecodeError):
            pass
    return {"last_retrain_utc": None, "models": {}}


def _save_state(state: dict, model: str | None = None) -> None:
    model = model or weather_models.from_data(DATA)
    path = weather_models.scoped(STATE, model)
    data_store.write_json(path, state)


def retrain_status(model: str | None = None) -> dict:
    state = _load_state(model)
    interval = _interval_days()
    enabled = _enabled()
    last = state.get("last_retrain_utc")
    nxt = None
    if last and enabled:
        nxt = (datetime.fromisoformat(last) + timedelta(days=interval)).isoformat()
    return {
        "last_retrain_utc": last,
        "next_retrain_utc": nxt,
        "interval_days": interval,
        "enabled": enabled,
        "models": state.get("models", {}),
    }


def _interval_days() -> int:
    try:
        opts = discovery.load_options(DATA)
        return max(1, int(opts.get("retrain_interval_days", 7)))
    except (OSError, json.JSONDecodeError, ValueError):
        return 7


def _enabled() -> bool:
    try:
        opts = discovery.load_options(DATA)
        return bool(opts.get("retrain_enabled", True))
    except (OSError, json.JSONDecodeError):
        return True


DRIFT_MIN_RETRAIN_GAP = timedelta(hours=24)


def _drift_detected() -> bool:
    try:
        path = weather_models.scoped(DATA / "drift_state.json", weather_models.from_data(DATA))
        return bool(json.loads(path.read_text(encoding="utf-8")).get("drift"))
    except (OSError, json.JSONDecodeError, AttributeError):
        return False


def _audit_frame() -> pd.DataFrame:
    audit = pipeline.read_audit(DATA)
    audit = audit[~audit.index.duplicated(keep="last")]
    full = pd.date_range(audit.index[0], audit.index[-1], freq="h", tz=UTC)
    return audit.reindex(full)


def _write_inverter_set(directory: Path, site: dict | None) -> None:
    """Record the inverter set a promoted bundle learned (see pipeline.bundle_inverter_set)."""
    payload = {"inverter_set": (site or {}).get("inverter_set")}
    if pipeline.load_basis(site) != "auto":
        payload["load_basis"] = pipeline.load_basis(site)
    (directory / pipeline.MODEL_SET_FILE).write_text(json.dumps(payload), encoding="utf-8")


def _other_set(final: Path, site: dict | None) -> bool:
    """Whether the live bundle learned another inverter set than the current one."""
    return pipeline.bundle_inverter_set(final) != (site or {}).get("inverter_set") or (
        final.name == "load_quantiles_v1" and pipeline.bundle_load_basis(final) != pipeline.load_basis(site or {})
    )


def _set_aside(final: Path, site: dict | None) -> None:
    """A live bundle of another inverter set that could not be replaced goes
    aside (<name>.other_set): the plan then runs on the fallback forecast."""
    if not (final / "bundle.json").exists() or not _other_set(final, site):
        return
    aside = final.with_name(final.name + ".other_set")
    if aside.exists():
        shutil.rmtree(aside)
    final.rename(aside)


def _swap_in(tmp: Path, final: Path) -> None:
    prev = final.with_name(final.name + ".prev")
    if prev.exists():
        shutil.rmtree(prev)
    if final.exists():
        final.rename(prev)
    tmp.rename(final)


RECENCY_HALF_LIFE_DAYS = 60.0  # a row this old weighs half as much as today's
MIN_HOLDOUT_ROWS = 72
EVAL_ISSUE_STEP = pd.Timedelta(hours=12)
HOUR = pd.Timedelta(hours=1)
# Panel settings this far from the PV model's own geometry retrain it on the
# new geometry: tilt and azimuth in degrees, peak power as a share.
GEOMETRY_TOLERANCE = {"tilt_deg": 3.0, "azimuth_deg": 5.0, "kwp": 0.05}
# Coordinates closer than this are the same place: well inside one cell of a
# weather model's grid, so rounding in the settings refetches nothing.
LOCATION_TOLERANCE_KM = 2.0


def location_moved(before: dict | None, now: dict) -> bool:
    """Whether two {latitude, longitude} points are further apart than the
    tolerance (great-circle distance); an unknown ``before`` counts as moved."""
    if not before:
        return True
    lat1, lon1, lat2, lon2 = (
        math.radians(float(v))
        for v in (before["latitude"], before["longitude"], now["latitude"], now["longitude"])
    )
    half = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(half)) > LOCATION_TOLERANCE_KM


def configured_geometry(site: dict) -> PvGeometry | PvArrays:
    """The arrays as the owner's settings (or a reliable learned fit) describe them."""
    return pipeline.site_pv_geometry(site, estimated_from_data=True)


def _array_list(geometry: PvGeometry | PvArrays) -> list[PvGeometry]:
    return list(geometry.arrays) if isinstance(geometry, PvArrays) else [geometry]


def _array_order(array: PvGeometry) -> tuple[float, float, float, str]:
    return (array.azimuth_deg, array.tilt_deg, array.kwp, array.tilt_schedule)


def geometry_changed(model: PvGeometry | PvArrays, site: dict) -> bool:
    """Whether the panel settings moved away from the geometry a PV model was built on.

    The model's features are clear-sky and plane-of-array power of that
    geometry, so a corrected azimuth, tilt or kWp in the settings means
    nothing until the model is rebuilt on it. The same holds for the site's
    coordinates, which also decide the weather it learned from. Several
    arrays are compared pairwise in a fixed order, so reordering them
    changes nothing.
    """
    configured = sorted(_array_list(configured_geometry(site)), key=_array_order)
    built = sorted(_array_list(model), key=_array_order)
    if location_moved(
        {"latitude": built[0].latitude, "longitude": built[0].longitude},
        {"latitude": configured[0].latitude, "longitude": configured[0].longitude},
    ):
        return True
    if len(configured) != len(built):
        return True
    for now, old in zip(configured, built, strict=True):
        turn = abs((now.azimuth_deg - old.azimuth_deg + 180.0) % 360.0 - 180.0)
        if (
            now.tilt_schedule != old.tilt_schedule
            or now.time_zone != old.time_zone
            or abs(now.tilt_deg - old.tilt_deg) > GEOMETRY_TOLERANCE["tilt_deg"]
            or turn > GEOMETRY_TOLERANCE["azimuth_deg"]
            or abs(now.kwp - old.kwp) > GEOMETRY_TOLERANCE["kwp"] * max(old.kwp, 0.1)
        ):
            return True
    return False


def pv_method_changed(models_dir: Path) -> bool:
    """Whether the saved PV model was fitted by an older method (TARGET_METHOD)."""
    try:
        meta = json.loads((models_dir / pipeline.PV_MODEL / "bundle.json").read_text("utf-8"))
    except (OSError, ValueError):
        return False
    return meta.get("target_method") != TARGET_METHOD


def pv_geometry_changed(models_dir: Path, site: dict) -> bool:
    """geometry_changed for the saved PV model, read from its metadata only."""
    try:
        meta = json.loads((models_dir / pipeline.PV_MODEL / "bundle.json").read_text("utf-8"))
        saved = meta.get("arrays") or [meta["geometry"]]
        arrays = [PvGeometry(**item) for item in saved]
        model = PvArrays(tuple(arrays)) if len(arrays) > 1 else arrays[0]
        return geometry_changed(model, site)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def recency_weights(index: pd.DatetimeIndex) -> pd.Series:
    """Exponential recency weights, so the models follow a changing site."""
    age_days = np.asarray((index[-1] - index) / pd.Timedelta(days=1), dtype=float)
    return pd.Series(np.power(0.5, age_days / RECENCY_HALF_LIFE_DAYS), index=index)


def _pinball_mean(actual: np.ndarray, predictions: dict) -> float:
    return float(np.mean([pinball_loss(actual, predictions[q], q) for q in QUANTILES]))


def _holdout_start(index: pd.DatetimeIndex, champion_until: str | None) -> pd.Timestamp:
    """First hour neither model was trained on: the last 14 days, or less.

    A champion refit on everything has seen data up to its training time;
    scoring it there would favour it, so the holdout starts after it.
    """
    start = index[-1] - pd.Timedelta(days=CALIBRATION_DAYS) + HOUR
    if champion_until:
        start = max(start, pd.Timestamp(champion_until).tz_convert(UTC) + HOUR)
    return start


def _short_history_split(target, start, train_rows, test_rows):
    """Move the split forward only if the initial fit would have too few targets."""
    valid = target.dropna().index
    if len(valid) >= train_rows + test_rows and valid[train_rows - 1] >= start:
        return valid[max(train_rows, min(len(valid) * 2 // 3, len(valid) - test_rows))]
    return start


def load_holdout_score(bundle, grid: pd.DataFrame, start) -> tuple[float | None, int]:
    """Mean P10/P50/P90 pinball loss on the production path.

    Causal 24 h forecasts issued every 12 h from ``start`` — exactly what the
    daily plan sees, so champion and challenger are compared on the
    question that matters, whatever features each of them uses.
    """
    actuals, predictions = [], {q: [] for q in QUANTILES}
    issue = pd.Timestamp(start)
    while issue + 23 * HOUR <= grid.index[-1]:
        end = issue + 23 * HOUR
        prediction = bundle.predict(grid.loc[:end], issue_time=issue).loc[issue:end]
        actual = grid["load_kw"].reindex(prediction.index)
        mask = actual.notna().to_numpy()
        actuals.append(actual.to_numpy(dtype=float)[mask])
        for q, label in QUANTILE_LABELS.items():
            predictions[q].append(prediction[f"load_{label}_kw"].to_numpy()[mask])
        issue += EVAL_ISSUE_STEP
    y = np.concatenate(actuals) if actuals else np.array([])
    if not y.size:
        return None, 0
    return _pinball_mean(y, {q: np.concatenate(v) for q, v in predictions.items()}), int(y.size)


def _try_load(loader, final: Path):
    if not (final / "bundle.json").exists():
        return None
    try:
        return loader(final)
    except Exception:
        return None  # an unreadable champion is replaced, never trusted


def _decide(result: dict, score_challenger, score_champion, champion) -> str | None:
    """Reason to keep the champion, or None to promote the challenger."""
    result["challenger_score"] = None if score_challenger is None else round(score_challenger, 4)
    result["champion_score"] = None if score_champion is None else round(score_champion, 4)
    if champion is None or score_champion is None:
        return None
    if score_challenger is None or score_challenger > score_champion:
        return "новая модель не лучше текущей на свежих данных"
    return None


def parse_holidays(raw) -> frozenset[str]:
    """Comma-separated recurring "MM-DD" dates; invalid chunks are skipped."""
    days = set()
    for chunk in str(raw or "").split(","):
        chunk = chunk.strip()
        try:
            month, day = (int(part) for part in chunk.split("-"))
        except ValueError:
            continue
        if 1 <= month <= 12 and 1 <= day <= 31:
            days.add(f"{month:02d}-{day:02d}")
    return frozenset(days)


def challenger_config(champion, site: dict | None) -> LoadFeatureConfig | None:
    """The current load recipe: site time zone, holidays, forecast temperature
    and lead-aware training. Champion/challenger decides whether it wins."""
    site = site or {}
    base = champion.config if champion else LoadFeatureConfig()
    return replace(
        base,
        time_zone=str(site.get("time_zone") or base.time_zone),
        holidays=parse_holidays(site["load_holidays"]) if "load_holidays" in site else base.holidays,
        forecast_temperature=True,
        lead_aware=True,
    )


def _retrain_load(
    audit: pd.DataFrame, site: dict | None = None, weather: pd.DataFrame | None = None
) -> dict:
    """Champion/challenger retrain of the load model.

    The challenger is fitted with the current recipe on data before the
    holdout and must score no worse than the live model on it. Only then is
    the model refitted on ALL history (the freshest weeks included) and
    swapped in, carrying the challenger's out-of-sample calibration offsets.
    A live model of another inverter set is no champion: it is replaced by a
    fit on the rows there are, or set aside when no fit is possible.
    """
    final = weather_models.scoped(MODELS, weather_models.selected(site)) / "load_quantiles_v1"
    final.parent.mkdir(parents=True, exist_ok=True)
    try:
        return _fit_load(final, audit, site, weather)
    except Exception:
        _set_aside(final, site)
        raise


def _fit_load(
    final: Path, audit: pd.DataFrame, site: dict | None, weather: pd.DataFrame | None
) -> dict:
    champion = _try_load(LoadQuantileBundle.load, final)
    other_set = champion is not None and _other_set(final, site)
    if other_set:
        champion = None  # learned part of today's sums: not a fair champion
    config = challenger_config(champion, site)
    # Seasonal features by the span of the history, not by the live model:
    # a model first trained on under a year would hand "no seasonality" down
    # to every later one. The duel decides whether the richer recipe wins.
    seasonal = None
    grid = pd.DataFrame(index=audit.index)
    grid["temp_air_observed_c"] = pd.to_numeric(audit["temp_air_observed_c"], errors="coerce")
    if weather is not None and "temperature_2m_previous_day1" in weather:
        # Day-ahead forecast as it was issued: the as-of twin of the live
        # forecast the daily plan feeds in.
        grid["temp_forecast_c"] = weather["temperature_2m_previous_day1"].reindex(grid.index)
    audit.attrs["backup_layout"] = (site or {}).get("backup_layout", "auto")
    # Only clean rows are training targets; outage hours would teach the
    # wrong consumption pattern — unless the whole house is on the backup
    # output, where an outage cuts nothing (learning.load_target_mask).
    grid["load_kw"] = learning.actual_series(audit, "load")
    weights = recency_weights(grid.index)
    start = _holdout_start(grid.index, champion.trained_until if champion else None)
    # Require a week's worth of consumption before enabling the early
    # comparison. A few weekdays alone can favour a poor replacement.
    if champion and grid.load_kw.count() >= 7 * 24:
        start = _short_history_split(grid.load_kw, start, 48, MIN_HOLDOUT_ROWS)
    pre, holdout = grid.loc[: start - HOUR], grid.loc[start:]
    result = {"train_rows": int(grid["load_kw"].notna().sum()), "holdout_from": start.isoformat()}
    if other_set:
        result["inverter_set_changed"] = True
    comparable = (
        pre["load_kw"].notna().sum() >= 48 and holdout["load_kw"].notna().sum() >= MIN_HOLDOUT_ROWS
    )
    if not comparable:
        if champion is not None:
            return {**result, "status": "kept", "reason": "мало свежих данных для сравнения"}
        # Fresh install with a short audit: fit on everything instead of failing.
        bundle = LoadQuantileBundle.fit(grid, config=config, seasonal=seasonal, sample_weight=weights)
        tail_start = grid.index[-24]
        if grid.loc[tail_start:, "load_kw"].notna().sum() >= 24:
            bundle.calibrate(grid, start=tail_start)
    else:
        challenger = LoadQuantileBundle.fit(
            pre, config=config, seasonal=seasonal, sample_weight=weights.loc[pre.index]
        )
        # Calibration rows are the last 14 days before the holdout, with the
        # earlier history passed along so their lag features are real.
        calib_start = pre.index[-1] - pd.Timedelta(days=CALIBRATION_DAYS) + HOUR
        if pre.loc[calib_start:, "load_kw"].notna().sum() >= 24:
            challenger.calibrate(pre, start=calib_start)
        score_challenger, pairs = load_holdout_score(challenger, grid, start)
        score_champion = load_holdout_score(champion, grid, start)[0] if champion else None
        result["holdout_pairs"] = pairs
        reason = _decide(result, score_challenger, score_champion, champion)
        if reason:
            return {**result, "status": "kept", "reason": reason}
        bundle = LoadQuantileBundle.fit(
            grid, config=challenger.config, seasonal=challenger.seasonal, sample_weight=weights
        )
        # Out-of-sample offsets for the refit: errors on the holdout only,
        # features with the full history before it.
        challenger.calibrate(grid, start=start)
        bundle.calibration_offsets = dict(challenger.calibration_offsets)
        bundle.calibrated_from = challenger.calibrated_from
        bundle.calibrated_until = challenger.calibrated_until
    tmp = final.with_name(final.name + ".new")
    bundle.save(tmp)
    _write_inverter_set(tmp, site)
    smoke = LoadQuantileBundle.load(tmp)
    smoke.predict(grid.loc[grid.index[-24:]])
    _swap_in(tmp, final)
    return {**result, "status": "promoted", "trained_until": grid.index[-1].isoformat()}


def _fetch_weather_chunk(site: dict, start: pd.Timestamp, end: pd.Timestamp, *, layers=True) -> pd.DataFrame:
    variables = list(WEATHER_VARIABLES)
    if layers:
        variables.extend(f"cloud_cover_{level}_previous_day1" for level in ("low", "mid", "high"))
    query = urllib.parse.urlencode(
        {
            "latitude": site["latitude"],
            "longitude": site["longitude"],
            "hourly": ",".join(variables),
            "start_date": str(start.date()),
            "end_date": str(end.date()),
            "timezone": "UTC",
            **weather_models.parameters(site),
        }
    )
    url = f"https://previous-runs-api.open-meteo.com/v1/forecast?{query}"
    request = urllib.request.Request(url, headers={"User-Agent": "emhass-shadow-addon"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        if layers and error.code == 400:
            return _fetch_weather_chunk(site, start, end, layers=False)
        raise
    frame = pd.DataFrame(payload["hourly"])
    frame["start_utc"] = pd.to_datetime(frame.pop("time"), utc=True)
    return frame.set_index("start_utc").sort_index()


def _ensure_weather_history(site: dict, needed_start: pd.Timestamp) -> pd.DataFrame:
    history_path = weather_models.scoped(WEATHER_HIST, weather_models.selected(site))
    history_path.parent.mkdir(parents=True, exist_ok=True)
    # The history records where it was fetched. Another place's (or one
    # written before the place was recorded) is refetched whole: extending it
    # would teach the PV model one site's weather against another's output.
    location_path = history_path.with_name(history_path.stem + ".location.json")
    here = {"latitude": float(site["latitude"]), "longitude": float(site["longitude"])}
    recorded = None
    if data_store.exists(location_path):
        try:
            recorded = data_store.read_json(location_path)
        except (OSError, ValueError):
            recorded = None
    existing = None
    if data_store.exists(history_path) and not location_moved(recorded, here):
        existing = data_store.read_frame(history_path)
        existing["start_utc"] = pd.to_datetime(
            existing["start_utc"], utc=True, format="mixed"
        )
        existing = existing.set_index("start_utc").sort_index()
    # The previous-runs archive publishes with a delay; stay a day behind.
    fetch_end = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(days=1)
    frames = [] if existing is None else [existing]
    incomplete = False  # a fetch failed: the retrain is retried the next day
    # Missing range BEFORE the stored file: happens when the audit grew
    # backwards (recorder backfill) after the weather file was first
    # written — the forward-only cursor would never fill those days.
    # A failed fetch never costs the history already stored: the retrain goes
    # on with it, and the missing range is fetched by a later one.
    if existing is not None and len(existing) and needed_start < existing.index[0]:
        cursor = needed_start
        limit = existing.index[0] - pd.Timedelta(hours=1)
        earlier = []
        try:
            while cursor <= limit:
                chunk_end = min(
                    cursor + pd.Timedelta(days=FETCH_CHUNK_DAYS) - pd.Timedelta(hours=1), limit
                )
                earlier.append(_fetch_weather_chunk(site, cursor, chunk_end))
                cursor = chunk_end + pd.Timedelta(hours=1)
                time.sleep(1)
        except Exception:
            # All or nothing: a partly filled range would look complete next
            # time. The newer hours are still fetched below.
            earlier, incomplete = [], True
        frames += earlier
    # Missing range after the stored file (the usual daily extension).
    cursor = needed_start
    if existing is not None and len(existing):
        cursor = max(needed_start, existing.index[-1] + pd.Timedelta(hours=1))
    try:
        while cursor <= fetch_end:
            chunk_end = min(cursor + pd.Timedelta(days=FETCH_CHUNK_DAYS) - pd.Timedelta(hours=1), fetch_end)
            frames.append(_fetch_weather_chunk(site, cursor, chunk_end))
            cursor = chunk_end + pd.Timedelta(hours=1)
            time.sleep(1)
    except Exception:
        if not frames:
            raise  # nothing stored and nothing fetched
        # The chunks fetched so far follow the stored hours without a gap: keep them.
        incomplete = True
    weather = pd.concat(frames)
    weather = weather[~weather.index.duplicated(keep="last")].sort_index()
    weather.attrs["incomplete"] = incomplete
    data_store.write_text(history_path, weather.reset_index().to_json(orient="records", lines=True, date_format="iso"))
    data_store.write_json(location_path, here)
    return weather


def _fill_audit_temperature(audit: pd.DataFrame, weather: pd.DataFrame | None) -> pd.DataFrame:
    """Backstop missing outdoor-temperature audit values from Open-Meteo.

    Sites without an outdoor sensor have an all-NaN temp column; the archived
    day-ahead temperature is close to the actual and keeps the temp_lag
    feature of the load model alive. Observed values always win.
    """
    # The column can be missing altogether: backfill rewrites the audit
    # without null fields, so a site with no outdoor sensor loses it, and
    # _retrain_load would then fail on the KeyError.
    observed = (
        pd.to_numeric(audit["temp_air_observed_c"], errors="coerce")
        if "temp_air_observed_c" in audit
        else pd.Series(np.nan, index=audit.index)
    )
    if weather is not None and "temperature_2m_previous_day1" in weather:
        observed = observed.fillna(weather["temperature_2m_previous_day1"].reindex(audit.index))
    return audit.assign(temp_air_observed_c=observed)


def pv_holdout_score(bundle, frame: pd.DataFrame) -> tuple[float | None, int]:
    """Mean pinball loss on daylight holdout rows with a measured target.

    Rows are chosen from the frame alone (measured value and a positive
    plane-of-array forecast), so both models are scored on the same hours.
    """
    actual = pd.to_numeric(frame["pv_measured_kw"], errors="coerce")
    mask = (actual.notna() & (frame["poa_forecast_kw"] > 0)).to_numpy()
    if not mask.any():
        return None, 0
    prediction = bundle.predict(frame)
    predictions = {
        q: prediction[f"pv_{label}_kw"].to_numpy()[mask] for q, label in QUANTILE_LABELS.items()
    }
    return _pinball_mean(actual.to_numpy(dtype=float)[mask], predictions), int(mask.sum())


def _retrain_pv(audit: pd.DataFrame, site: dict, weather: pd.DataFrame | None = None) -> dict:
    """Champion/challenger retrain of the PV model (see _retrain_load)."""
    final = weather_models.scoped(MODELS, weather_models.selected(site)) / pipeline.PV_MODEL
    final.parent.mkdir(parents=True, exist_ok=True)
    try:
        return _fit_pv(final, audit, site, weather)
    except Exception:
        _set_aside(final, site)
        raise


def _charge_headroom(audit, limit):
    """Evidence that a configured charge limit is too low for solar charging.

    Use only completed UTC days. Never change hardware limits, stored flags
    or evaluation targets. Near-full batteries still count as throttled.
    """
    required = {"soc_mean", "export_kwh", "battery_power_kw_raw_sign", "grid_power_kw_raw_sign",
                "solar_elevation_deg", "pv_measured_kw", "pv_filter"}
    if not limit or limit <= 0 or not required.issubset(audit) or audit.empty:
        return pd.Series(False, index=audit.index)
    charge = -audit.battery_power_kw_raw_sign
    solar = (
        audit.pv_filter.isin(["keep", "grid_quality", "possible_curtailment"])
        & audit.solar_elevation_deg.gt(10) & audit.soc_mean.between(0, pipeline.CURTAIL_TAPER_SOC, inclusive="left")
        & audit.export_kwh.between(0, .01) & audit.grid_power_kw_raw_sign.abs().le(pipeline.FLOW_EPS_KW)
        & audit.pv_measured_kw.ge(charge) & charge.ge(limit * pipeline.CURTAIL_SATURATION)
    )
    # At least three different days so one extreme reading cannot set the median.
    peaks = charge.where(solar & charge.gt(limit * 1.1)).resample("D").max()
    prior = peaks.shift().rolling(30, min_periods=3).median()
    observed = prior.reindex(audit.index, method="ffill")
    return solar & charge.lt(observed * pipeline.CURTAIL_SATURATION)


def _pv_frames(geometry, weather, audit, site):
    # Indexed at mid-hour, inputs aligned to the measured hour (see
    # pipeline.pv_weather_frame).
    frame = pipeline.pv_weather_frame(geometry, weather, audit.index, "_previous_day1")
    boundaries = pv_periods.boundaries(site)
    if boundaries:
        dates = pv_periods.local_dates(frame.index, site)
        frame["historical_clearsky_kw"] = clear_sky_power_kw(geometry, frame.index)
        # Never infer which hours belonged to a partially commissioned day.
        frame.loc[dates.isin(boundaries), "poa_forecast_kw"] = np.nan
        for start, end in zip(["", *boundaries], boundaries):
            mask = (dates > start) & (dates < end)
            if not mask.any():
                continue
            installed = [a for a in pv_periods.versions(site) if pv_periods.active(a, dates[mask][0])]
            if not installed:
                frame.loc[mask, "poa_forecast_kw"] = np.nan
                continue
            old = configured_geometry(dict(site, panel_kwp=installed[0]["kwp"],
                panel_name=installed[0]["name"], panel_mppt=installed[0].get("mppt"),
                panel_start=installed[0].get("start"), pv_history=[], _pv_starts={},
                panel_tilt_schedule=installed[0].get("tilt_schedule", ""),
                panel_tilt_deg=installed[0]["tilt_deg"], panel_azimuth_deg=installed[0]["azimuth_deg"],
                extra_pv_arrays=installed[1:]))
            past = pipeline.pv_weather_frame(old, weather, audit.index[mask], "_previous_day1")
            frame.loc[mask, "poa_forecast_kw"] = past.poa_forecast_kw
            frame.loc[mask, "historical_clearsky_kw"] = clear_sky_power_kw(old, past.index)
    # A recorded day has no trustworthy change hour. Keep it out of both targets.
    if site.get("_tilt_log"):
        moved = {day for a in pv_periods.versions(site) for day in (tilt.changes(site, a) or {})}
        frame.loc[pv_periods.local_dates(frame.index, site).isin(moved), "poa_forecast_kw"] = np.nan
    measured = pd.to_numeric(audit["pv_measured_kw"], errors="coerce")
    # Re-check censoring on every stored row: hours recorded before the
    # taper/saturation rules existed still say "keep" in pv_filter, and
    # grid_quality rows were never checked (that filter comes first).
    censored = pipeline.pv_sink_limited_mask(audit, site.get("max_charge_kw"))
    frame["pv_measured_kw"] = measured.where(
        learning.pv_target_mask(audit) & ~censored
    ).to_numpy()
    # Hours without as-of weather cannot teach the weather->power mapping.
    frame["pv_measured_kw"] = frame["pv_measured_kw"].where(frame["poa_forecast_kw"].notna())
    # Throttled hours are "at least this much" for P10/P50 (see
    # PvQuantileBundle.fit); dropping them hid the hours that came out
    # sunnier than forecast and biased the model low, most in winter.
    # Scores and calibration stay on exact rows (``frame``).
    flagged = audit["pv_filter"] == "possible_curtailment"
    lower = (
        audit["pv_filter"].isin(["keep", "grid_quality", "possible_curtailment"])
        & (censored | flagged)
        & measured.notna()
    ).to_numpy() & frame["poa_forecast_kw"].notna().to_numpy()
    lower_bound = pd.Series(lower, index=frame.index)
    fit_frame = frame.copy()
    fit_frame["pv_measured_kw"] = np.where(lower, measured.to_numpy(), frame["pv_measured_kw"])
    # Relax only the fitting label. Keep the original, conservative
    # validation population even when a station can charge faster on PV.
    lower_bound &= ~_charge_headroom(audit, site.get("max_charge_kw")).to_numpy()
    return frame, fit_frame, lower_bound


def _select_history(frame, fit, lower, geometry, site, start, cls, result):
    """Prefer the current installation. Admit older periods only on forward evidence."""
    boundary = pv_periods.latest(site)
    if not boundary:
        return frame, fit, lower
    current = pv_periods.local_dates(frame.index, site) > boundary
    frame = frame.loc[current]
    usable = frame.pv_measured_kw.notna() & frame.historical_clearsky_kw.ge(0.1)
    result.update(current_since=boundary, current_hours=int(usable.sum()), history="current")
    if usable.sum() < 24:
        raise ValueError("Нужно 24 дневных часа измерений после изменения состава панелей")
    recent = fit.loc[current]
    measured = frame.loc[usable & (frame.index >= start) & frame.poa_forecast_kw.gt(0)]
    if (usable.loc[frame.index < start].sum() >= 24 and len(measured) >= 24
            and pv_periods.local_dates(measured.index, site).nunique() >= 7
            and fit.loc[~current, "pv_measured_kw"].notna().any()):
        errors = {}
        for label, rows in (("base", recent), ("historical", fit)):
            train = rows.loc[rows.index < start]
            model = cls.fit(train, geometry, sample_weight=recency_weights(train.index),
                            lower_bound=lower.loc[train.index])
            errors[label] = model.predict(measured).pv_p50_kw - measured.pv_measured_kw
        errors = pd.DataFrame(errors)
        result["period_mae_kw"] = errors.abs().mean().round(4).rename({"base": "current"}).to_dict()
        if pv_lab.winner(errors.tz_convert(site["time_zone"])) == "historical":
            result["history"] = "historical"
            return frame, fit, lower
    return frame, recent, lower.loc[recent.index]


def _stamp_pv(folder, site):
    _write_inverter_set(folder, site)
    (folder / "pv_periods.json").write_text(json.dumps(pv_periods.signature(site)))


def _fit_ecmwf(final, audit, site, weather=None):
    """Independent P50 for Auto, trained on ECMWF previous-day forecasts."""
    if weather is None:
        weather = _ensure_weather_history(dict(site, open_meteo_model="ecmwf"), audit.index[0])
    geometry = configured_geometry(site)
    exact, frame, lower = _pv_frames(geometry, weather, audit, site)
    _, frame, lower = _select_history(exact, frame, lower, geometry, site,
                                      _holdout_start(frame.index, None), pv_lab.WeatherBundle, {})
    frame = frame.dropna(subset=["pv_measured_kw", "poa_forecast_kw"])
    bundle = pv_lab.WeatherBundle.fit(
        frame, geometry, sample_weight=recency_weights(frame.index), lower_bound=lower.loc[frame.index]
    )
    tmp = final.with_name(final.name + ".new")
    bundle.save(tmp)
    _stamp_pv(tmp, site)
    PvQuantileBundle.load(tmp).predict(frame.tail(24))
    _swap_in(tmp, final)


def _fit_pv(final: Path, audit: pd.DataFrame, site: dict, weather: pd.DataFrame | None) -> dict:
    champion = _try_load(PvQuantileBundle.load, final)
    if champion and not pv_periods.compatible(final, site):
        champion = None
    other_set = champion is not None and _other_set(final, site)
    moved = champion is not None and not other_set and geometry_changed(champion.geometry, site)
    if champion is not None and not moved and not other_set:
        pipeline.refresh_tilts(champion, site)
        geometry = champion.geometry  # reuse confirmed site geometry
        ratio_max = champion.ratio_max
        min_clearsky = champion.min_clearsky_kw
    else:
        # Fresh install, the owner corrected the panels in the settings, or
        # the model learned another inverter set: build on the settings'
        # geometry. The old model is not a fair champion: the rebuilt one wins.
        geometry = configured_geometry(site)
        ratio_max = 1.2
        min_clearsky = 0.1
        champion = None
    weather = _ensure_weather_history(site, audit.index[0]) if weather is None else weather
    frame, fit_frame, lower_bound = _pv_frames(geometry, weather, audit, site)
    start = _holdout_start(frame.index, champion.trained_until if champion else None)
    result = {}
    frame, fit_frame, lower_bound = _select_history(
        frame, fit_frame, lower_bound, geometry, site, start, PvQuantileBundle, result
    )
    # A first PV bundle can be trained on just 24 hours. Do not freeze it
    # until 84 perfect hours have accumulated on a heavily curtailed site.
    short = champion is not None and frame.pv_measured_kw.count() < 48 + MIN_HOLDOUT_ROWS // 2
    train_min, test_min = (24, 12) if short else (48, MIN_HOLDOUT_ROWS // 2)
    if champion:
        start = _short_history_split(frame.pv_measured_kw, start, train_min, test_min)
    weights = recency_weights(fit_frame.index)
    pre, holdout = frame.loc[: start - HOUR], frame.loc[start:]
    result.update(train_rows=int((fit_frame.pv_measured_kw.notna() & ~lower_bound).sum()),
                  holdout_from=max(start, frame.index[0]).isoformat())
    if moved:
        result["geometry_changed"] = True
    if other_set:
        result["inverter_set_changed"] = True
    # A champion fitted without lower bounds is scored on exact rows only, the
    # very sample that hid its low bias; one fitted with false lower bounds
    # (v1) has seen the hours it is scored on: rebuild once, without the duel.
    method_changed = champion is not None and getattr(champion, "target_method", None) != TARGET_METHOD
    if method_changed:
        result["target_method_changed"] = True
    comparable = (
        pre["pv_measured_kw"].notna().sum() >= train_min
        and ("historical_clearsky_kw" not in pre or
             (pre.pv_measured_kw.notna() & pre.historical_clearsky_kw.ge(min_clearsky)).sum() >= 24)
        and holdout["pv_measured_kw"].notna().sum() >= test_min
    )
    if short:
        sample = holdout[holdout.pv_measured_kw.notna() & holdout.poa_forecast_kw.gt(0)]
        comparable &= len(sample) >= test_min and sample.index.normalize().nunique() >= 3
    fit = {"ratio_max": ratio_max, "min_clearsky_kw": min_clearsky}
    weather_model = None
    if not comparable:
        if champion is not None and not method_changed:
            return {**result, "status": "kept", "reason": "мало свежих данных для сравнения"}
        # Fresh install with a short audit: fit on everything instead of failing.
        bundle = PvQuantileBundle.fit(
            fit_frame, geometry, **fit, sample_weight=weights, lower_bound=lower_bound
        )
        try:
            bundle.calibrate(frame.loc[frame.index[-24:]])
        except ValueError:
            pass  # too few usable calibration rows: keep zero offsets
    else:
        train = fit_frame.loc[fit_frame.index < start]
        training = dict(**fit, sample_weight=weights.loc[train.index], lower_bound=lower_bound.loc[train.index])
        challenger = PvQuantileBundle.fit(train, geometry, **training)
        selected = PvQuantileBundle
        measured = holdout[holdout.pv_measured_kw.notna() & (holdout.poa_forecast_kw > 0)]
        if len(measured) >= 24 and measured.index.normalize().nunique() >= 7:
            weather_model = pv_lab.WeatherBundle.fit(train, geometry, **training)
            errors = pd.DataFrame({
                k: b.predict(measured).pv_p50_kw - measured.pv_measured_kw
                for k, b in (("base", challenger), ("weather", weather_model))
            })
            result["pv_mae_kw"] = errors.abs().mean().round(4).to_dict()
            if pv_lab.winner(errors) == "weather" and (
                pv_holdout_score(weather_model, measured)[0] <= pv_holdout_score(challenger, measured)[0]
            ):
                challenger, selected = weather_model, pv_lab.WeatherBundle
        result["candidate"] = "weather" if selected is pv_lab.WeatherBundle else "base"
        try:
            challenger.calibrate(
                pre.loc[pre.index[-1] - pd.Timedelta(days=CALIBRATION_DAYS) + HOUR :]
            )
        except ValueError:
            pass
        score_challenger, rows = pv_holdout_score(challenger, holdout)
        score_champion = (
            pv_holdout_score(champion, holdout)[0] if champion and not method_changed else None
        )
        result["holdout_rows"] = rows
        reason = _decide(result, score_challenger, score_champion, champion)
        if short and not reason and score_champion is not None:
            old = champion.predict(measured).pv_p50_kw - measured.pv_measured_kw
            new = challenger.predict(measured).pv_p50_kw - measured.pv_measured_kw
            if new.abs().mean() >= old.abs().mean() or new.clip(lower=0).sum() > old.clip(lower=0).sum():
                reason = "на короткой истории нет улучшения без роста завышений"
        if reason:
            return {**result, "status": "kept", "reason": reason}
        bundle = selected.fit(
            fit_frame, geometry, **fit, sample_weight=weights, lower_bound=lower_bound
        )
        try:
            challenger.calibrate(holdout)  # out-of-sample offsets for the refit
            bundle.calibration_offsets = dict(challenger.calibration_offsets)
            bundle.calibrated_from = challenger.calibrated_from
            bundle.calibrated_until = challenger.calibrated_until
        except ValueError:
            pass
    tmp = final.with_name(final.name + ".new")
    if (tmp / "weather").exists():
        shutil.rmtree(tmp / "weather")
    bundle.save(tmp)
    if weather_model is not None and selected is PvQuantileBundle and final.name == pipeline.PV_MODEL:
        # Retain the independent weather challenger for the residual ensemble.
        weather_model.save(tmp / "weather")
    _stamp_pv(tmp, site)
    smoke = PvQuantileBundle.load(tmp)
    smoke.predict(frame.loc[frame.index[-24:]])
    _swap_in(tmp, final)
    return {
        **result,
        "status": "promoted",
        "excluded_rows": bundle.excluded_rows,
        "lower_bound_rows": bundle.lower_bound_rows,
        "trained_until": audit.index[-1].isoformat(),
    }


def _panel_key(site: dict) -> list:
    """Panel settings as stored in the state; extra arrays are appended only
    when set, then the site's coordinates."""
    key = [site.get(k) for k in ("panel_tilt_deg", "panel_azimuth_deg", "panel_kwp")]
    if site.get("panel_tilt_schedule"):
        key.append(site["panel_tilt_schedule"])
    if site.get("extra_pv_arrays"):
        key.append([{k: v for k, v in a.items() if k != "mppt"} for a in site["extra_pv_arrays"]])
    key.extend([site.get("latitude"), site.get("longitude")])
    return key


def _inverter_set(opts: dict) -> str | None:
    """The current inverter set (None: the master alone, or options too
    incomplete to resolve, where the plan cannot run either)."""
    try:
        return pipeline.inverter_set_fingerprint(pipeline.resolve_entities(opts))
    except Exception:
        return None


def _incompatible_models(models_dir, site):
    foreign = any(
        (models_dir / name / "bundle.json").exists() and _other_set(models_dir / name, site)
        for name in ("load_quantiles_v1", pipeline.PV_MODEL)
    )
    live = models_dir / pipeline.PV_MODEL
    wrong_pv = (live / "bundle.json").exists() and (
        not pv_periods.compatible(live, site) or pv_geometry_changed(models_dir, site)
    )
    return foreign, wrong_pv


def retrain_if_due(force: bool = False, site: dict | None = None) -> dict:
    """Retrain both bundles when the configured interval elapsed (or forced).

    The retrain_enabled option gates only the automatic schedule; a forced run
    (panel button) is an explicit action and always goes ahead.
    """
    model = weather_models.selected(site) if site is not None else weather_models.from_data(DATA)
    models_dir = weather_models.scoped(MODELS, model)
    state = _load_state(model)
    if not force and hardware.outdated(DATA):
        # Results of an older hardware estimator (a 60-day blend of two
        # batteries, say) are replaced now, whatever the retrain schedule.
        try:
            opts = discovery.load_options(DATA)
            hardware.save(DATA, hardware.identify(_audit_frame(), opts))
        except Exception as error:  # advisory; the next run tries again
            print(f"hardware identification skipped: {error!r}", flush=True)
    if site is None:
        opts, _, _ = hardware.effective_options(
            discovery.load_options(DATA), hardware.load(DATA)
        )
        site = {
            "latitude": opts["latitude"],
            "longitude": opts["longitude"],
            "panel_kwp": opts.get("panel_kwp", 7.0),
            "panel_mppt": opts.get("panel_mppt"),
            "panel_name": opts.get("panel_name"),
            "panel_start": opts.get("panel_start"),
            "pv_history": opts.get("pv_history"),
            "_pv_starts": opts.get("_pv_starts", {}),
            "_tilt_log": opts.get("_tilt_log", []),
            "entity_pv_power": opts.get("entity_pv_power"),
            "panel_tilt_deg": opts.get("panel_tilt_deg", 26.0),
            "panel_tilt_schedule": opts.get("panel_tilt_schedule", ""),
            "panel_azimuth_deg": opts.get("panel_azimuth_deg", 195.0),
            "extra_pv_arrays": opts.get("extra_pv_arrays") or [],
            "extra_inverters": opts.get("extra_inverters") or [],
            "max_charge_kw": opts.get("max_charge_kw"),
            "time_zone": opts.get("time_zone"),
            "load_holidays": opts.get("load_holidays", ""),
            "backup_layout": opts.get("backup_layout", "auto"),
            "open_meteo_model": model,
            "inverter_set": _inverter_set(opts),
        }
    # A new PV input contract (pipeline.PV_MODEL) leaves no usable PV model
    # after an upgrade: retrain once, right away, whatever the schedule says.
    upgrade = (
        state.get("pv_model_tried") != pipeline.PV_MODEL
        and not (models_dir / pipeline.PV_MODEL / "bundle.json").exists()
    )
    # Corrected panels in the settings (or a learned geometry autotune now
    # trusts) mean nothing to a model built on the old geometry: right away too.
    periods = pv_periods.signature(site)
    changed_periods = state.get("pv_periods") != periods
    # A crash after rebuilding the audit can leave an incompatible live bundle.
    target = site.get("inverter_set")
    panels = _panel_key(site)
    foreign, wrong_pv = _incompatible_models(models_dir, site)
    # Compare the on-disk bundle even when the schedule state already records
    # the new configuration. Retry a failed rebuild daily, never every hour.
    incompatible = foreign or wrong_pv
    pending = state.get("pv_rebuild_pending", False)
    changed_basis = state.get("load_basis", "auto") != pipeline.load_basis(site)
    changed_set = foreign and (state.get("set_tried", "") != target or changed_basis)
    changed_geometry = wrong_pv and state.get("pv_geometry_tried") != panels
    upgrade = upgrade or changed_periods or changed_set or changed_geometry or (incompatible and not pending)
    mppt_key = mppt.scope(site, site.get("inverter_set"))
    if mppt_key:
        upgrade = upgrade or state.get("mppt_key") != mppt_key
    # So does a better fitting method: the old model keeps the errors it learned.
    upgrade = upgrade or (
        state.get("pv_method_tried") != TARGET_METHOD and pv_method_changed(models_dir)
    )
    # A bundle set aside as another inverter set's (<name>.other_set) leaves
    # the plan on the fallback forecast: retry daily, not on the schedule.
    set_aside = any(
        not (models_dir / name / "bundle.json").exists()
        and (models_dir / f"{name}.other_set" / "bundle.json").exists()
        for name in ("load_quantiles_v1", pipeline.PV_MODEL)
    )
    set_aside = set_aside or incompatible or pending
    if not force and not upgrade and not set_aside and not _enabled():
        return retrain_status(model)
    interval = _interval_days()
    last = state.get("last_retrain_utc")
    # Models to fit: both, or only the failed ones on the daily retry of a
    # failure. A model that can never be fitted (no PV sensor) must not put
    # the other one through a fresh duel on a three-day holdout every day.
    only: set[str] | None = None
    if changed_periods and not foreign and not force and (models_dir / "load_quantiles_v1" / "bundle.json").exists():
        only = {"pv"}
    if not force and not upgrade and last:
        age = datetime.now(UTC) - datetime.fromisoformat(last)
        # A model whose last retrain failed (no weather, too little history)
        # is retried daily like a set-aside one, not after the whole interval.
        failed = bool(state.get("weather_incomplete")) or any(
            isinstance(info, dict) and info.get("status") == "failed"
            for info in (state.get("models") or {}).values()
        )
        scheduled = age >= timedelta(days=interval) or (
            set_aside and age >= DRIFT_MIN_RETRAIN_GAP
        )
        # Drift (persistent bias or a collapsed P10-P90 band on the last week
        # of issued forecasts) retrains early, at most once a day.
        if not scheduled and _drift_detected() and age >= DRIFT_MIN_RETRAIN_GAP:
            scheduled = True
        if not scheduled:
            if not failed or age < DRIFT_MIN_RETRAIN_GAP:
                return retrain_status(model)
            if not state.get("weather_incomplete"):
                only = {
                    name
                    for name, info in (state.get("models") or {}).items()
                    if isinstance(info, dict) and info.get("status") == "failed"
                }
    result = {"started_utc": datetime.now(UTC).isoformat(), "models": {}}
    try:
        audit = _audit_frame()
        if "inverter_set" in site:
            # Keep the hourly grid for lag features, but never fit a foreign reading.
            stamps = audit.get("inverter_set", pd.Series(index=audit.index, dtype=object))
            current = stamps.eq(target).fillna(False) if target is not None else stamps.isna()
            audit = audit.where(current)
            if audit.dropna(how="all").empty:
                raise ValueError("no history for the current inverter set")
    except (OSError, ValueError) as error:
        # No audit yet (fresh install before its first history pull): do not
        # stamp the attempt, or the next try would wait a whole interval.
        result["models"]["load"] = {"status": "failed", "error": f"audit: {error}"}
        result["models"]["pv"] = {"status": "failed", "error": f"audit: {error}"}
        state["models"] = result["models"]
        _save_state(state, model)
        return retrain_status(model)
    # Models fitted on a weather history with a hole are "kept" or "promoted",
    # not "failed": remembered here so that the retrain is retried in a day.
    try:
        weather = _ensure_weather_history(site, audit.index[0])
        state["weather_incomplete"] = bool(getattr(weather, "attrs", {}).get("incomplete"))
    except Exception:
        weather = None  # load model can still fit without temperature
        state["weather_incomplete"] = True
    audit = _fill_audit_temperature(audit, weather)
    try:
        ent = pipeline.resolve_entities(discovery.load_options(DATA))
        audit = pipeline.assume_no_export(audit, ent, site.get("max_charge_kw"))
    except Exception:
        pass  # options too incomplete to resolve: the rows stay as written
    power = None
    if mppt_key and (only is None or "pv" in only):
        try:
            power = mppt.training_history(DATA, site, audit)
            periods = pv_periods.signature(site)
            mppt_key = mppt.scope(site, site.get("inverter_set"))
        except Exception as exc:
            print(f"MPPT history unavailable: {exc}", flush=True)
    for name, fit_model in (("load", _retrain_load), ("pv", _retrain_pv)):
        if only is not None and name not in only:
            result["models"][name] = (state.get("models") or {}).get(name) or {"status": "kept"}
            continue
        try:
            result["models"][name] = fit_model(audit, site, weather)
        except Exception as error:  # keep the live bundle on any failure
            result["models"][name] = {"status": "failed", "error": str(error)[:300]}
    try:
        if force or hardware.due(DATA):
            opts = discovery.load_options(DATA)
            hardware.save(DATA, hardware.identify(audit, opts))
    except Exception as error:  # hardware learning is advisory; never fail the retrain on it
        print(f"hardware identification skipped: {error!r}", flush=True)
    if (model == "auto" and (only is None or "pv" in only)
            and (models_dir / pipeline.PV_MODEL / "bundle.json").exists()
            and result["models"]["pv"].get("status") in ("promoted", "kept")):
        try:
            _fit_ecmwf(models_dir / pipeline.ECMWF_MODEL, audit, site)
        except Exception as exc:
            print(f"ECMWF retrain skipped: {exc}", flush=True)
    if mppt_key and (only is None or "pv" in only):
        if power is not None and weather is not None:
            mppt.schedule(models_dir, mppt_key, site, audit, weather, power)
        state["mppt_key"] = mppt_key
    # Stamp only once a model is live: until then every run retries, so a
    # site whose history is still too short trains the day it is not.
    if any((models_dir / name / "bundle.json").exists() for name in ("load_quantiles_v1", pipeline.PV_MODEL)):
        state["last_retrain_utc"] = result["started_utc"]
    state["pv_model_tried"] = pipeline.PV_MODEL
    state["pv_method_tried"] = TARGET_METHOD
    # Once per panel setting: a rebuild that could not be promoted is not
    # retried on every run, only on the schedule or the next settings change.
    state["pv_geometry_tried"] = _panel_key(site)
    state["pv_periods"] = periods
    state["set_tried"] = target
    state["load_basis"] = pipeline.load_basis(site)
    if pending or changed_periods or incompatible:
        state["pv_rebuild_pending"] = (
            result["models"]["pv"].get("status") == "failed"
            or any(_incompatible_models(models_dir, site))
        )
    state["models"] = result["models"]
    _save_state(state, model)
    return retrain_status(model)
