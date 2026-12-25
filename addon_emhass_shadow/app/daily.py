"""Per-day energy statistics for the panel, computed from the hourly audit.

The key subtlety is PV curtailment censoring: with no grid feed-in, a full
battery makes the inverter throttle the panels to match the load, so measured
PV under-reports what the array could have produced. For the same limited
hours marked in the chart, estimated loss is the difference between model
potential and measured output. Sign conventions verified against the site data: battery power
is negative while charging, grid power is positive while importing.
"""

import bisect
import os
import threading
from pathlib import Path
from zoneinfo import ZoneInfo

import charts
import data_store
import discovery
import learning
import numpy as np
import pandas as pd
import pipeline
import pv_periods
import weather_models

from emhass.pv_quantiles import try_load

DATA = Path(os.environ.get("EMHASS_SHADOW_DATA", "/data"))
WEATHER_HIST = DATA / "weather_previous_day1.jsonl"
MODELS = DATA / "models"


_PREDICT_LOCK = threading.Lock()


def _potential_pv(bundle, hours: pd.DatetimeIndex) -> pd.Series:
    """Model P50 for the given hours; NaN where as-of weather is missing."""
    history_path = weather_models.scoped(WEATHER_HIST, weather_models.from_data(DATA))
    if not data_store.exists(history_path):
        return pd.Series(np.nan, index=hours)
    weather = data_store.read_frame(history_path)
    weather["start_utc"] = pd.to_datetime(weather["start_utc"], utc=True)
    weather = weather.set_index("start_utc").sort_index()
    weather = weather[~weather.index.duplicated(keep="last")]
    frame = pipeline.pv_weather_frame(bundle.geometry, weather, hours, "_previous_day1")
    frame = frame.dropna(subset=["poa_forecast_kw"])
    if frame.empty:
        return pd.Series(np.nan, index=hours)
    with _PREDICT_LOCK:
        prediction = bundle.predict(frame)["pv_p50_kw"]
    prediction.index = prediction.index - pipeline.HALF_HOUR  # back to hour starts
    return prediction.reindex(hours)


def _early_solcast_kwh(
    entries: list[dict], issues: list[pd.Timestamp], day: pd.Timestamp, before: pd.Timestamp,
    daylight: pd.DatetimeIndex,
) -> float | None:
    """The day's PV P50 (kWh) as Solcast forecast it before sunrise."""
    earlier = entries[: bisect.bisect_left(issues, before)]  # the log is in issue order
    if not earlier:
        return None
    hours = charts.day_hours(day)
    p50 = {h: f["p50"] for h in hours if (f := charts._forecast(earlier, h, "solcast", before))}
    return round(sum(p50.values()), 2) if p50 and all(h in p50 for h in daylight) else None


def daily_stats(days: int | None = 14, now: pd.Timestamp | None = None) -> list[dict]:
    audit_path = DATA / "hourly_audit.jsonl"
    if not data_store.exists(audit_path):
        return []
    opts = discovery.load_options(DATA)
    tz = ZoneInfo(opts.get("time_zone", "UTC"))
    audit = pipeline.read_audit(DATA)

    today = (pd.Timestamp.now(tz) if now is None else now.tz_convert(tz)).normalize()
    # Calendar days, not 24 h steps: across a clock change a Timedelta lands
    # at 01:00 or 23:00 and then no day would match its hours.
    if days is not None:
        first_day = today - pd.DateOffset(days=days - 1)
        audit = audit[audit.index >= first_day.tz_convert("UTC")]
    audit = audit[audit.index < (today + pd.DateOffset(days=1)).tz_convert("UTC")]
    audit = audit[~audit.index.duplicated(keep="last")]
    if audit.empty:
        return []

    folder = weather_models.scoped(MODELS, weather_models.selected(opts)) / pipeline.PV_MODEL
    boundaries = pv_periods.boundaries(opts)
    limited = charts.throttled_hours(audit)
    curtailed = audit[limited]
    if boundaries:
        curtailed = curtailed.loc[pv_periods.local_dates(curtailed.index + pd.Timedelta(minutes=30), opts) > boundaries[-1]]
    potential = None
    if not curtailed.empty and pv_periods.compatible(folder, opts):
        bundle = data_store.load_model(try_load, folder)
        if bundle is not None:
            potential = _potential_pv(bundle, curtailed.index)

    try:
        history = learning.ForecastHistory(DATA)
    except OSError:
        history = None

    # Validate each hourly series once. Keep the sums per local day so
    # missing measurements and partial days retain their original semantics.
    load = pd.to_numeric(audit["load_kw"], errors="coerce")
    pv = pd.to_numeric(audit["pv_measured_kw"], errors="coerce")
    grid = pd.to_numeric(audit["grid_power_kw_raw_sign"], errors="coerce")
    coverage = audit.get("flow_grid_s", pd.Series(np.nan, index=audit.index))
    # Legacy rows carry only a signed mean, never a measured export.
    imported = grid.clip(lower=0).where(coverage.isna(), audit.get("flow_import", np.nan))
    valid_load = np.isfinite(load) & (load >= 0)
    prepared = audit.assign(
        load_kw=load, pv_measured_kw=pv, flow_grid_s=coverage, imported=imported,
        battery_kw=pd.to_numeric(audit["battery_power_kw_raw_sign"], errors="coerce"),
        grid_hours=valid_load & np.isfinite(imported),
        pv_hours=valid_load & np.isfinite(pv) & (pv >= 0),
        autonomous=(load - imported).clip(lower=0), limited=limited,
    )
    rows = []
    for day, chunk in prepared.groupby(prepared.index.tz_convert(tz).normalize()):
        load, pv, batt = chunk["load_kw"], chunk["pv_measured_kw"], chunk["battery_kw"]
        imported, exported = chunk["imported"], chunk.get("flow_export")
        grid_hours, pv_hours = chunk["grid_hours"], chunk["pv_hours"]
        coverage = chunk["flow_grid_s"]
        autonomous = chunk["autonomous"][grid_hours]
        partial = len(chunk) != len(charts.day_hours(day)) or not (grid_hours & pv_hours).all()
        partial = partial or bool((coverage < 3600).any())
        try:
            entries = history.for_day(day) if history else []
        except OSError:
            entries = []
        issues = [pd.Timestamp(e["issue_utc"]) for e in entries]
        cutoff = charts.sun_cutoff(day, opts)
        daylight = charts.daylight_hours(day, opts, chunk)
        plan = charts.day_forecast(entries, day, pv, cutoff)
        cur_hours = chunk.index[chunk["limited"]]
        lost = None
        if potential is not None and len(cur_hours):
            # Loss is the part of the potential ABOVE what was actually
            # produced; summing the raw potential would count production too.
            values = potential.reindex(cur_hours)
            measured = pd.to_numeric(chunk.loc[cur_hours, "pv_measured_kw"], errors="coerce")
            diff = (values - measured).clip(lower=0)
            if diff.notna().all():
                lost = float(diff.sum())
        stamp = day.date().isoformat()
        rows.append(
            {
                "date": stamp,
                "pv_change": stamp in boundaries,
                "pv_kwp": pv_periods.capacity(opts, stamp) if boundaries else None,
                "today": bool(day == today),  # still running: its sums are partial
                "partial": bool(partial),
                "autonomous_kwh": float(autonomous.sum()),
                "autonomy_load_kwh": float(load[grid_hours].sum()),
                "generation_kwh": float(pv[pv_hours].sum()),
                "generation_load_kwh": float(load[pv_hours].sum()),
                "load_kwh": round(float(load.sum(min_count=1)), 2)
                if load.notna().any()
                else None,
                "pv_measured_kwh": round(float(pv.sum(min_count=1)), 2)
                if pv.notna().any()
                else None,
                "pv_plan_kwh": plan["kwh"] if plan else None,
                "pv_plan_from": plan["from"] if plan else None,
                "pv_plan_issued": plan["issued"] if plan else None,
                "pv_partial": day < today and charts.pv_incomplete(pv, daylight),
                "pv_solcast_kwh": _early_solcast_kwh(entries, issues, day, cutoff, daylight),
                "pv_curtailed_hours": len(cur_hours),
                "pv_limited_hours": len(cur_hours),
                "pv_curtailment_loss_kwh": round(lost, 2) if lost is not None else None,
                "battery_charge_kwh": round(abs(float(batt[batt < 0].sum())), 2),
                "battery_discharge_kwh": round(float(batt[batt > 0].sum()), 2),
                "grid_import_kwh": round(float(imported.sum()), 2)
                if imported.notna().any()
                else None,
                "grid_estimated": bool(coverage.isna().any()),
                "grid_export_kwh": round(float(exported.sum()), 2)
                if exported is not None and exported.notna().any() and coverage.notna().all()
                else None,
                "min_soc_pct": round(float(pd.to_numeric(chunk["soc_mean"], errors="coerce").min() * 100), 1)
                if chunk["soc_mean"].notna().any()
                else None,
                "grid_down_hours": int((chunk["raw_grid_status"] == "outage").sum()),
            }
        )
    return rows
