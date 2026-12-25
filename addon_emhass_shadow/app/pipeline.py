"""Shadow pipeline for the Solar Reserve add-on.

Adapted from data/forecast_training/daily_shadow.py to run inside the add-on:
  * Home Assistant API through the Supervisor proxy (SUPERVISOR_TOKEN),
  * site/battery parameters from /data/options.json,
  * one persistent data store under /data,
  * summary delivered as a persistent notification in Home Assistant.

Inverter writes remain gated by the configured apply_mode.
"""

import bisect
import csv
import dataclasses
import hashlib
import http.client
import json
import math
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import adapter
import calibration
import certifi
import data_store
import deferrable
import discovery
import ensemble
import ensemble_v3
import forecast_review as review
import hardware
import learning
import mppt
import numpy as np
import optimize
import options_meta
import pandas as pd
import policy
import pv_daily
import pv_lab
import pv_periods
import pv_source
import settings_lists
import snow
import solcast
import solcast_blend
import tilt
import tuner
import weather_models

from emhass.battery_planning import FloorProfile, ForecastStep, floor_profile
from emhass.load_quantiles import LoadQuantileBundle
from emhass.outage_log import OutageEvent, read_events, record_observation_csv
from emhass.outage_risk import OutageRiskProfile, outage_risk_profile
from emhass.pv_quantiles import (
    PvArrays,
    PvGeometry,
    PvQuantileBundle,
    clear_sky_power_kw,
    plane_power_kw,
    solar_cache,
)
from emhass.reserve import (
    LoadObservation,
    ReservePlan,
    ReserveSettings,
    calculate_reserve,
    pv_aware_reserve,
)

DATA = Path("/data")
SHARE = Path("/share/emhass_shadow")
HA_BASE = "http://supervisor/core"
SITE_ID = "home"
HORIZON_HOURS = 24
PLAN_HOURS = 48  # MPC planning horizon; only the first day is applied/reported
METRICS = DATA / "metrics.jsonl"

MEAN_SENSOR_FIELDS = {
    "load_kw": ("entity_load_power", 0.001),
    "critical_load_kw": ("entity_critical_load_power", 0.001),
    "pv_measured_kw": ("entity_pv_power", 0.001),
    "battery_power_kw_raw_sign": ("entity_battery_power", 0.001),
    "grid_power_kw_raw_sign": ("entity_grid_power", 0.001),
    "temp_air_observed_c": ("entity_outdoor_temperature", 1.0),
}

TLS_CONTEXT = ssl.create_default_context(cafile=certifi.where())


def stored_options() -> dict:
    """The options as saved (only what the owner set, plus older versions' leftovers)."""
    return json.loads((DATA / "options.json").read_text())


def options() -> dict:
    """Explicit owner settings over built-in defaults; no implicit discovery."""
    return discovery.load_options(DATA)


def option_sources() -> dict[str, str]:
    return discovery.sources(stored_options(), None, discovery.ha_location(DATA))


def refresh_ha_location() -> dict:
    """Keep Home Assistant's home location for options left unset; {} on failure."""
    try:
        return discovery.save_ha_location(DATA, ha_get("/api/config", 5))
    except Exception as error:  # offline core: the last kept location stays
        print(f"Home Assistant location not read: {error}", flush=True)
        return {}


def _plain_number(value) -> float | None:
    """A manual constant where an entity id was expected, else None.

    Options like the outdoor temperature accept "20" as a fixed value
    instead of a sensor; entity ids never parse as finite floats.
    """
    try:
        number = float(str(value or "").strip())
    except ValueError:
        return None
    return number if math.isfinite(number) else None


SUMMED_FIELDS = (
    "load_kw",
    "critical_load_kw",
    "pv_measured_kw",
    "battery_power_kw_raw_sign",
    "grid_power_kw_raw_sign",
)


def sum_parts(values: list) -> float | None:
    """Sum of per-inverter readings; None when any is missing (never a partial sum)."""
    if not values or any(v is None for v in values):
        return None
    return float(sum(values))


def configured_export_counters(ent: dict) -> list[str]:
    """Export counter entities that are set (an empty field or "none" is not one)."""
    counters = ent.get("export_counters") or [ent.get("export_counter")]
    return [c for c in counters if str(c or "").strip().lower() not in ("", "none")]


def export_without_counter(grid_kw) -> float:
    """Export (kWh in the hour) of a site with no export counter: what the
    grid power sensor shows flowing out (grid > 0 is import), else none.

    The counter is optional, and most such sites do not export. One that
    does would otherwise have every full-battery hour taken for throttled
    PV, though the panels' output went to the grid in full.
    """
    grid = _finite(grid_kw)
    return -grid if grid is not None and grid < -FLOW_EPS_KW else 0.0


def assume_no_export(audit: pd.DataFrame, ent: dict, max_charge_kw=None) -> pd.DataFrame:
    """Audit rows as a site without an export counter means them: no export
    beyond what the grid power sensor shows (export_without_counter).

    The counter is optional ("leave the field empty if there is none"), but
    rows written before export was taken as zero there carry
    "missing_or_invalid_export" and are no PV target: the PV model of such a
    site never trained. They are relabelled here, in memory, by the rules of
    apply_quality_filters; with a counter configured nothing changes.
    """
    if configured_export_counters(ent) or "pv_filter" not in audit or "soc_mean" not in audit:
        return audit
    export = audit["export_kwh"] if "export_kwh" in audit else pd.Series(np.nan, index=audit.index)
    rows = (
        (audit["pv_filter"] == "missing_or_invalid_export")
        & pd.to_numeric(export, errors="coerce").isna()
        & pd.to_numeric(audit["soc_mean"], errors="coerce").notna()
    )
    if not rows.any():
        return audit
    audit = audit.copy()
    grid = audit["grid_power_kw_raw_sign"] if "grid_power_kw_raw_sign" in audit else None
    assumed = (
        pd.Series(0.0, index=audit.index) if grid is None else grid.map(export_without_counter)
    )
    audit["export_kwh"] = pd.to_numeric(export, errors="coerce").mask(rows, assumed)
    limited = pv_sink_limited_mask(audit.loc[rows], max_charge_kw)
    bad_grid = audit.loc[rows, "grid_quality"].isin(["recorded_outage", "low_grid_voltage", "unknown"])
    audit.loc[rows, "possible_pv_curtailment"] = limited
    audit.loc[rows, "pv_filter"] = np.where(
        bad_grid, "grid_quality", np.where(limited, "possible_curtailment", "keep")
    )
    return audit


def inverter_set_fingerprint(ent: dict) -> str | None:
    """Identity of the summed sensor set, None for a single inverter.

    Sorted, so reordering the extra inverters keeps the set (and its history).
    """
    if len(ent["inverters"]) <= 1 and not ent.get("ct_backup") and ent.get("backup_layout") != "whole":
        return ent.get("pv_source")
    sensors = {field: sorted(map(list, pairs)) for field, pairs in ent["sum_sensors"].items()}
    identity = [sensors, sorted(ent["export_counters"])]
    if ent.get("banks"):
        identity.append(ent["banks"])
    payload = json.dumps(identity, sort_keys=True)
    return hashlib.sha1(payload.encode()).hexdigest()[:12]


# Sidecar of a saved load/PV bundle: the inverter set it was trained on.
MODEL_SET_FILE = "inverter_set.json"
OTHER_SET_REASON = "модель обучена на другом составе инверторов"


def bundle_inverter_set(directory: Path) -> str | None:
    """Inverter set a saved bundle learned; a missing sidecar is the master alone."""
    try:
        return json.loads((Path(directory) / MODEL_SET_FILE).read_text(encoding="utf-8"))["inverter_set"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def load_basis(opts):
    """Keep forecasts trained for different consumption targets separate."""
    layout = (opts or {}).get("backup_layout", "auto")
    return layout if layout in ("partial", "flexible") else "auto"


def bundle_load_basis(directory):
    try:
        return json.loads((Path(directory) / MODEL_SET_FILE).read_text()).get("load_basis", "auto")
    except (OSError, ValueError, AttributeError):
        return "auto"


def _role_pairs(ent: dict, field: str) -> list[tuple[str, float]]:
    """Sensors summed into one audit field (the master's pair when none are listed)."""
    pairs = ent.get("sum_sensors", {}).get(field)
    return list(pairs) if pairs else [ent["mean_sensors"][field]]


def _extra_template(extra: dict, key: str) -> str:
    """An extra inverter's zone template; "none" (any case) means not set."""
    text = str(extra.get(key) or "")
    return "" if text.strip().lower() == "none" else text


def _zone_entities(template: str, zones: range) -> list[str]:
    """One inverter's zone entities; none for a template that cannot be
    expanded or does not give every zone its own entity (options saved in the
    Supervisor tab skip the panel's check). Without {n} all zones would share
    one entity, and every zone's target would be written into it."""
    try:
        entities = [template.format(n=n) for n in zones]
    except (KeyError, IndexError, ValueError):
        return []
    return entities if len(set(entities)) == len(entities) else []


def resolve_entities(opts: dict) -> dict:
    """Entity map: every HA entity id comes from the add-on options.

    TOU zone entities use templates with {n} (zone number, 1..tou_zones)
    so a different naming scheme is one string instead of twelve.
    """
    caps = adapter.caps(opts)
    zones = range(1, caps.zones + 1)
    master_tou = bool(opts["tou_soc_entity_template"] and opts["tou_time_entity_template"])
    master_soc = _zone_entities(opts["tou_soc_entity_template"], zones) if master_tou else []
    master_time = _zone_entities(opts["tou_time_entity_template"], zones) if master_tou else []
    if not (master_soc and master_time):
        master_soc, master_time = [], []  # one bad template: no zones, never half of them
    inverters = [
        {
            "name": opts.get("inverter_name", settings_lists.MASTER_INVERTER_NAME),
            "soc": opts["entity_battery_soc"],
            "tou_soc": master_soc,
            "tou_time": master_time,
            "tou_grid_charge": caps.grid_charge_entities(),
        }
    ]
    sum_sensors = {
        field: [(opts[MEAN_SENSOR_FIELDS[field][0]], MEAN_SENSOR_FIELDS[field][1])]
        for field in SUMMED_FIELDS
    }
    export_counters = [opts["entity_export_counter"]]
    for extra in opts.get("extra_inverters") or []:
        for field in SUMMED_FIELDS:
            key, scale = MEAN_SENSOR_FIELDS[field]
            entity = str(extra.get(key) or "").strip()
            if entity:
                sum_sensors[field].append((entity, scale))
        counter = str(extra.get("entity_export_counter") or "").strip()
        if counter:
            export_counters.append(counter)
        soc_tpl = _extra_template(extra, "tou_soc_entity_template")
        time_tpl = _extra_template(extra, "tou_time_entity_template")
        charge_tpl = _extra_template(extra, "tou_grid_charge_entity_template")
        tou_soc = _zone_entities(soc_tpl, zones) if soc_tpl and time_tpl else []
        tou_time = _zone_entities(time_tpl, zones) if tou_soc else []
        inverters.append(
            {
                "name": extra.get("name", ""),
                "soc": str(extra.get("entity_battery_soc") or "").strip(),
                "tou_soc": tou_soc if tou_time else [],
                "tou_time": tou_time,
                "tou_grid_charge": _zone_entities(charge_tpl, zones) if charge_tpl.strip() else [],
            }
        )
    # Load already includes non-backup consumers. Never add CTs to it.
    layout = opts.get("backup_layout", "auto")
    phases = settings_lists.ct_pairs(opts.get("ct_power_pairs"))
    total = sum_sensors["load_kw"]
    derived = bool(phases and layout != "whole" and sum_sensors["critical_load_kw"] == total)
    if layout == "whole":
        sum_sensors["critical_load_kw"] = total
    elif derived:
        sum_sensors["critical_load_kw"] = total + [
            part for ext, internal in phases for part in ((ext, -0.001), (internal, 0.001))
        ]
    return {
        "backup_layout": layout, "ct_pairs": phases, "ct_backup": derived,
        "banks": settings_lists.battery_banks(opts),
        "topology": opts.get("inverter_topology", "single"),
        "pv_source": opts.get("_pv_source"),
        "inverters": inverters,
        "sum_sensors": sum_sensors,
        "export_counters": export_counters,
        "mean_sensors": {
            field: (total[0] if field == "critical_load_kw" and layout == "whole" else (opts[key], scale))
            for field, (key, scale) in MEAN_SENSOR_FIELDS.items()
        },
        "soc": opts["entity_battery_soc"],
        "export_counter": opts["entity_export_counter"],
        "grid_binary": opts["entity_grid_status"],
        "voltages": (
            {"grid_min_v": opts["entity_grid_voltage"]}
            if str(opts.get("entity_grid_voltage") or "").strip()
            else {}
        ),
        "tou_soc": master_soc,
        "tou_time": master_time,
        "tou_grid_charge": caps.grid_charge_entities(),
        "floor_input": opts["floor_input_entity"],
    }


def _token() -> str:
    return os.environ["SUPERVISOR_TOKEN"]


# One read of every HA state per planning run instead of one request per
# entity (~50 in sequence: entity checks, zone SOC/time, grid-charge flags,
# SOC, floor). Any service call that can change a state drops it, so the
# read-backs after a write and everything later read live again; a stale
# snapshot (a run that died midway) expires on its own.
STATES_MAX_AGE_S = 300.0
_STATES: dict[str, dict] | None = None
_STATES_AT = 0.0


def snapshot_states() -> None:
    global _STATES, _STATES_AT
    _STATES = None
    try:
        states = ha_get("/api/states", timeout=60)
    except Exception:
        return  # entity reads fall back to one request each
    if isinstance(states, list):
        _STATES = {s["entity_id"]: s for s in states if isinstance(s, dict) and "entity_id" in s}
        _STATES_AT = time.monotonic()


def drop_states() -> None:
    global _STATES
    _STATES = None


def ha_get(path: str, timeout: float = 180, *, fresh: bool = False):
    states = None if fresh else _STATES
    if (
        states is not None
        and path.startswith("/api/states/")
        and time.monotonic() - _STATES_AT < STATES_MAX_AGE_S
    ):
        cached = states.get(path[len("/api/states/") :])
        if cached is not None:
            return cached
    request = urllib.request.Request(
        HA_BASE + path, headers={"Authorization": f"Bearer {_token()}"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def ha_service(domain: str, service: str, payload: dict, *, timeout=60) -> None:
    if domain != "persistent_notification":
        drop_states()  # a write: what follows must read the device live
    request = urllib.request.Request(
        f"{HA_BASE}/api/services/{domain}/{service}",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {_token()}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=timeout):
        pass


def notify_problem(key: str, title: str, message: str | None) -> None:
    """Raise (or clear, when message is None) a persistent error notification.

    One stable notification_id per problem kind: repeated failures update the
    same notification instead of stacking, and recovery dismisses it. Sent
    regardless of the plan-notification toggle — a broken input is exactly
    what the owner must see. Never raises: alerting must not break the plan.
    """
    try:
        if message is None:
            ha_service(
                "persistent_notification",
                "dismiss",
                {"notification_id": f"emhass_shadow_problem_{key}"},
            )
        else:
            ha_service(
                "persistent_notification",
                "create",
                {
                    "title": title,
                    "message": message,
                    "notification_id": f"emhass_shadow_problem_{key}",
                },
            )
    except Exception:
        pass


def fetch_history(start: datetime, end: datetime, entities: list[str]) -> dict[str, list[dict]]:
    entities = [e for e in entities if str(e or "").strip()]
    if not entities:
        return {}
    query = urllib.parse.urlencode(
        {
            "filter_entity_id": ",".join(entities),
            "end_time": end.isoformat(),
            "minimal_response": "",
        }
    )
    path = f"/api/history/period/{urllib.parse.quote(start.isoformat())}?{query}"
    rows = {}
    for entity_states in ha_get(path):
        if entity_states:
            rows[entity_states[0]["entity_id"]] = entity_states
    return rows


def _state_value(state: dict) -> str | None:
    return state.get("state") if "state" in state else state.get("s")


def _state_at(state: dict) -> datetime | None:
    """Time of a history row: ISO text, or epoch seconds (compressed format).

    None when the row carries no usable time (a null seen on fresh installs):
    callers skip such a row instead of failing the whole run.
    """
    for key in ("last_updated", "last_changed", "lu", "lc"):
        value = state.get(key)
        if isinstance(value, str):
            return datetime.fromisoformat(value).astimezone(UTC)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return datetime.fromtimestamp(value, UTC)
    return None


def numeric_samples(states: list[dict], scale: float) -> list[tuple[datetime, float]]:
    samples = []
    for state in states:
        value = _state_value(state)
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        at = _state_at(state)
        if at is not None:
            samples.append((at, number * scale))
    samples.sort()
    return samples


def gauge_samples(states: list[dict], scale: float) -> list[tuple[datetime, float | None]]:
    """Like numeric_samples, but a non-numeric state ("unavailable",
    "unknown", NaN) is kept as None: the sensor stopped reporting there, so
    its last number must not be carried into the following hours."""
    samples = []
    for state in states:
        try:
            number = float(_state_value(state))
        except (TypeError, ValueError):
            number = math.nan
        at = _state_at(state)
        if at is not None:
            samples.append((at, number * scale if math.isfinite(number) else None))
    samples.sort(key=lambda item: item[0])
    return samples


def _carried(samples: list[tuple], hour: datetime):
    """Last sample value before the hour, as stored (numeric or status str)."""
    before = [value for at, value in samples if at < hour]
    return before[-1] if before else None


def hourly_mean(samples, hour):
    """Time-weighted mean over the hour, carrying the last pre-hour value.

    HA records state changes, so a plain mean of the samples inside the hour
    is wrong whenever the value changes mid-hour: 1 kW held for 59 minutes
    plus 5 kW for 1 minute would average to 3 kW instead of ≈1.07 kW. Each
    value is weighted by the time it was in effect inside the hour; the mean
    is normalized by the covered duration. No samples at all -> carried
    value, or None when nothing precedes the hour either.
    """
    end = hour + timedelta(hours=1)
    points = [(at, value) for at, value in samples if at < end]
    segments: list[tuple[datetime, datetime, float]] = []
    seg_start: datetime | None = None
    seg_value: float | None = None
    for at, value in points:
        if at <= hour:
            # Value in effect at the hour start (carried in).
            seg_start, seg_value = hour, value
        else:
            if seg_value is not None and seg_start is not None:
                segments.append((seg_start, at, seg_value))
            seg_start, seg_value = at, value
    if seg_value is not None and seg_start is not None:
        segments.append((seg_start, end, seg_value))
    segments = [seg for seg in segments if seg[2] is not None]  # sensor unavailable
    if not segments:
        return None
    weighted = sum((b - a).total_seconds() * v for a, b, v in segments)
    covered = sum((b - a).total_seconds() for a, b, v in segments)
    return float(weighted / covered) if covered > 0 else None


def hourly_min(samples, hour):
    inside = [v for at, v in samples if hour <= at < hour + timedelta(hours=1)]
    values = [v for v in inside if v is not None]
    if values:
        return float(min(values))
    return None if inside else _carried(samples, hour)  # only "unavailable" inside: no data


def counter_delta(states, hour):
    samples = numeric_samples(states, 1.0)
    before = [v for at, v in samples if at <= hour]
    after = [v for at, v in samples if at <= hour + timedelta(hours=1)]
    if not before or not after:
        return None
    return max(0.0, float(after[-1] - before[-1]))


def solar_elevation(latitude, longitude, hour):
    import pvlib

    midpoint = pd.DatetimeIndex([hour + timedelta(minutes=30)])
    position = pvlib.location.Location(latitude, longitude).get_solarposition(midpoint)
    return float(position["apparent_elevation"].iloc[0])


def grid_status_series(states):
    """(timestamp, status) transitions from HA history.

    "unknown"/"unavailable" states are kept as "unknown": dropping them would
    silently stretch the previous known state over recorder/sensor outages.
    An unknown blip shorter than 15 minutes that is immediately followed by a
    known state is swallowed — it is a reconnect artifact, not a grid event.
    Consecutive duplicate statuses collapse into one transition.
    """
    raw = []
    for state in states:
        status = {"on": "up", "off": "down"}.get(_state_value(state), "unknown")
        at = _state_at(state)
        if at is not None:
            raw.append((at, status))
    raw.sort()
    series = []
    for index, (at, status) in enumerate(raw):
        if status == "unknown":
            following = raw[index + 1] if index + 1 < len(raw) else None
            if (
                following is not None
                and following[1] != "unknown"
                and following[0] - at < timedelta(minutes=15)
            ):
                continue
        if series and series[-1][1] == status:
            continue
        series.append((at, status))
    return series


CURTAIL_FULL_SOC = 0.95  # battery full: nothing absorbs a PV surplus
CURTAIL_TAPER_SOC = 0.90  # BMS tapers charge current near full
CURTAIL_SATURATION = 0.9  # share of max charge power counted as "charging flat out"
FLOW_EPS_KW = 0.05  # hourly mean power below this is "no flow"
# A throttling inverter still takes a trickle from the grid or the battery:
# only a draw above both limits shows that the sun did not cover the house.
SHORTFALL_MIN_KW = 0.1
SHORTFALL_LOAD_SHARE = 0.1


def _finite(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def pv_shortfall(battery_kw, grid_kw, load_kw=None) -> bool:
    """Whether the house took noticeably more than the sun gave: the grid or
    the battery covered the rest, so the panels already gave all they could.

    Told from the power drawn, not from load minus PV: the load sensor may see
    only a part of the house. Unknown powers count as no draw.
    """
    drawn = sum(max(_finite(power) or 0.0, 0.0) for power in (battery_kw, grid_kw))
    load = _finite(load_kw) or 0.0
    return drawn > max(SHORTFALL_MIN_KW, SHORTFALL_LOAD_SHARE * load)


def pv_sink_limited(
    soc_mean, export_kwh, battery_kw, grid_kw, max_charge_kw=None, load_kw=None
) -> bool:
    """Whether measured PV was likely throttled for lack of a sink.

    With feed-in closed the inverter caps PV at load + battery charge, so
    measured PV is only a lower bound of what the array could produce.
    Exporting means a sink existed, and a shortfall (pv_shortfall) means the
    house took all there was, so the hour is never flagged then; otherwise three signatures (sign convention: battery < 0 charging,
    grid > 0 importing):

    * battery full (SOC >= 95 %);
    * charge taper: SOC >= 90 %, battery charging, no grid import — the BMS
      limits the current, the surplus above it is throttled;
    * charge saturation: battery charging at >= 90 % of max_charge_kw with
      no grid import — load + max charge is the ceiling.

    On a no-export site export is always 0, so the former rule
    (SOC >= 95 % and no export) missed the taper and saturation hours; they
    reached the PV model as "cloudy" rows and pulled the forecast down.
    Values may be None/NaN (unknown): an unknown export never flags.
    """
    soc = _finite(soc_mean)
    export = _finite(export_kwh)
    if soc is None or export is None or export > 0.01:
        return False
    if pv_shortfall(battery_kw, grid_kw, load_kw):
        return False
    if soc >= CURTAIL_FULL_SOC:
        return True
    battery = _finite(battery_kw)
    charging_kw = -battery if battery is not None and battery < 0 else 0.0
    grid = _finite(grid_kw)
    if charging_kw <= FLOW_EPS_KW or (grid is not None and grid > FLOW_EPS_KW):
        return False
    if soc >= CURTAIL_TAPER_SOC:
        return True
    limit = _finite(max_charge_kw)
    return bool(limit) and charging_kw >= CURTAIL_SATURATION * limit


def pv_sink_limited_mask(audit: pd.DataFrame, max_charge_kw=None) -> pd.Series:
    """pv_sink_limited over stored audit rows (columns may be absent)."""

    def column(name: str) -> pd.Series:
        if name in audit:
            return audit[name]
        return pd.Series(np.nan, index=audit.index)

    return pd.Series(
        [
            pv_sink_limited(soc, export, battery, grid, max_charge_kw, load)
            for soc, export, battery, grid, load in zip(
                column("soc_mean"),
                column("export_kwh"),
                column("battery_power_kw_raw_sign"),
                column("grid_power_kw_raw_sign"),
                column("load_kw"),
                strict=True,
            )
        ],
        index=audit.index,
        dtype=bool,
    )


def pv_observations(audit, max_charge_kw=None):
    """Exact daylight targets and separate lower bounds for the online models."""
    exact = learning.actual_series(audit, "pv")
    if exact.empty:
        return exact, exact
    censored = pv_sink_limited_mask(audit, max_charge_kw)
    limited = audit.pv_filter.eq("possible_curtailment") | (
        audit.pv_filter.isin(["keep", "grid_quality"]) & censored
    )
    measured = pd.to_numeric(audit.pv_measured_kw, errors="coerce")
    daylight = pd.to_numeric(audit.solar_elevation_deg, errors="coerce") > 10
    valid = np.isfinite(measured) & (measured >= 0) & daylight
    return exact.where(valid & ~limited), measured.where(valid & limited).dropna()


def clear_false_curtailment(audit: pd.DataFrame) -> pd.DataFrame:
    """Stored rows by today's rule: before 0.42.0 every hour with a full
    battery was written as throttled, also when the house took more than the
    sun gave (see pv_shortfall)."""
    if "pv_filter" not in audit:
        return audit
    flagged = audit["pv_filter"] == "possible_curtailment"
    if "possible_pv_curtailment" in audit:
        flagged |= audit["possible_pv_curtailment"].eq(True)
    if not flagged.any():
        return audit
    powers = audit.reindex(columns=["battery_power_kw_raw_sign", "grid_power_kw_raw_sign", "load_kw"])
    false = flagged & np.array([pv_shortfall(*row) for row in powers.itertuples(index=False)])
    if not false.any():
        return audit
    audit = audit.copy()
    audit.loc[false & (audit["pv_filter"] == "possible_curtailment"), "pv_filter"] = "keep"
    if "possible_pv_curtailment" in audit:
        audit.loc[false, "possible_pv_curtailment"] = False
    return audit


def build_audit_rows(history, hours, latitude, longitude, ent, max_charge_kw=None):
    means = {}
    constants = {}
    summed = {}  # field -> parts of several inverters: ("const", kW) or ("mean", samples)
    for field, (entity, scale) in ent["mean_sensors"].items():
        pairs = _role_pairs(ent, field) if field in ent.get("sum_sensors", {}) else []
        if len(pairs) > 1:
            summed[field] = [
                ("const", manual * sc)
                if (manual := _plain_number(e)) is not None
                else ("mean", gauge_samples(history.get(e, []), sc))
                for e, sc in pairs
            ]
            continue
        manual = _plain_number(entity)
        if manual is not None:
            constants[field] = manual * scale
        else:
            means[field] = gauge_samples(history.get(entity, []), scale)
    if ent.get("banks"):
        # Recorder reports asynchronously. Merge simultaneous changes before
        # sampling the site so an unavailable pack never becomes a partial sum.
        events = {}
        for sensor in ent["banks"]:
            for at, value in gauge_samples(history.get(sensor, []), 1):
                events.setdefault(at, {})[sensor] = value
        current = {}
        soc = []
        for at in sorted(events):
            current.update(events[at])
            value = site_soc(ent, current.get)
            soc.append((at, None if value is None else value / 100))
    else:
        soc = gauge_samples(history.get(ent["soc"], []), 0.01)
    voltages = {
        field: gauge_samples(history.get(entity, []), 1.0)
        for field, entity in ent["voltages"].items()
    }
    grid_series = grid_status_series(history.get(ent["grid_binary"], []))
    history_start = grid_series[0][0] if grid_series else None
    fingerprint = inverter_set_fingerprint(ent) if "inverters" in ent else None

    rows = []
    for hour in hours:
        row = {"start_utc": hour.isoformat().replace("+00:00", ".000Z")}
        for field, samples in means.items():
            row[field] = hourly_mean(samples, hour)
        row.update(constants)
        ups_parts = []
        for field, parts in summed.items():
            values = [v if kind == "const" else hourly_mean(v, hour) for kind, v in parts]
            row[field] = sum_parts(values)
            if field == "critical_load_kw":
                ups_parts = values
        soc_inside = [v for at, v in soc if hour <= at < hour + timedelta(hours=1)]
        soc_hour = [v for v in soc_inside if v is not None]
        carried_soc = None if soc_inside else _carried(soc, hour)
        row["soc_mean"] = float(np.mean(soc_hour)) if soc_hour else carried_soc
        row["soc_max"] = float(max(soc_hour)) if soc_hour else carried_soc
        # No counter configured: only what the grid power sensor shows going out.
        counters = configured_export_counters(ent)
        row["export_kwh"] = (
            sum_parts([counter_delta(history.get(c, []), hour) for c in counters])
            if counters
            else export_without_counter(row.get("grid_power_kw_raw_sign"))
        )
        for field, samples in voltages.items():
            row[field] = hourly_min(samples, hour)
        elevation = solar_elevation(latitude, longitude, hour)
        row["solar_elevation_deg"] = elevation

        in_hour = [s for at, s in grid_series if hour <= at < hour + timedelta(hours=1)]
        carried = _carried(grid_series, hour)
        mins = [row[f] for f in ent["voltages"] if row[f] is not None]
        low_voltage = bool(mins) and min(mins) <= 50.0
        if history_start is not None and hour >= history_start.replace(
            minute=0, second=0, microsecond=0
        ):
            # The carried state matters: a long outage (or a long sensor
            # unavailability) has no new transitions inside the hour, but the
            # grid is still down (or still unobserved) — never mark it "up".
            if "down" in in_hour or carried == "down":
                row["raw_grid_status"] = "outage"
                row["grid_quality"] = (
                    "low_grid_voltage" if low_voltage else "recorded_outage"
                )
            elif "unknown" in in_hour or carried == "unknown":
                row["raw_grid_status"] = "unknown"
                row["grid_quality"] = "low_grid_voltage" if low_voltage else "unknown"
            else:
                row["raw_grid_status"] = "up"
                row["grid_quality"] = (
                    "low_grid_voltage" if low_voltage else "recorded_up"
                )
        elif not grid_series:
            row["raw_grid_status"] = "unknown"
            row["grid_quality"] = "unknown"
        else:
            row["raw_grid_status"] = "outside_history"
            row["grid_quality"] = "low_grid_voltage" if low_voltage else "voltage_not_flagged"

        _check_ct_backup(row, ent, ups_parts)
        apply_quality_filters(row, max_charge_kw)
        row["split"] = "live"
        if fingerprint is not None:
            row["inverter_set"] = fingerprint
        rows.append(row)
    return rows


def valid_ct_parts(values, count):
    # Last two signed contributions per phase are -external and +internal.
    parts = values[-2 * count:]
    return (len(parts) == 2 * count and None not in parts
            and all(a + b <= .05 for a, b in zip(parts[::2], parts[1::2], strict=True)))


def _check_ct_backup(row, ent, parts):
    if not ent.get("ct_backup"):
        return
    total, ups = row.get("load_kw"), row.get("critical_load_kw")
    if (total is None or ups is None or total < 0 or ups < -0.05 or ups > total + 0.05
            or not valid_ct_parts(parts, len(ent["ct_pairs"]))):
        # Missing/reversed CT must never imply zero reserve.
        row["critical_load_kw"] = total
        row["backup_uncertain"] = True
    else:
        row["critical_load_kw"] = min(total, max(0.0, ups))


def apply_quality_filters(row: dict, max_charge_kw=None) -> None:
    """Training filters of one audit row (shared by recorder and statistics rows)."""
    bad_grid = row["grid_quality"] in ("recorded_outage", "low_grid_voltage", "unknown")
    if row.get("load_kw") is None or row.get("critical_load_kw") is None:
        row["load_filter"] = "invalid_target"
    elif bad_grid:
        row["load_filter"] = "grid_quality"
    else:
        row["load_filter"] = "keep"

    if row["solar_elevation_deg"] <= 10.0:
        row["pv_filter"] = "outside_daylight"
        row["possible_pv_curtailment"] = False
        return
    curtailment = pv_sink_limited(
        row.get("soc_mean"),
        row.get("export_kwh"),
        row.get("battery_power_kw_raw_sign"),
        row.get("grid_power_kw_raw_sign"),
        max_charge_kw,
        row.get("load_kw"),
    )
    row["possible_pv_curtailment"] = bool(curtailment)
    if row.get("pv_measured_kw") is None:
        row["pv_filter"] = "invalid_target"
    elif row.get("export_kwh") is None or row.get("soc_mean") is None:
        row["pv_filter"] = "missing_or_invalid_export"
    elif bad_grid:
        row["pv_filter"] = "grid_quality"
    elif curtailment:
        row["pv_filter"] = "possible_curtailment"
    else:
        row["pv_filter"] = "keep"


BACKFILL_CHUNK_DAYS = 3  # recorder fetches are chunked; one long range can time out


def _audit_entities(ent) -> list[str]:
    # Empty option values ("") and manual constants ("20") must never reach
    # the history query: a non-entity filter_entity_id entry makes HA answer
    # 400 Bad Request.
    def usable(e) -> bool:
        return bool(str(e or "").strip()) and _plain_number(e) is None

    entities = [
        e
        for e in (
            [e for e, _ in ent["mean_sensors"].values()]
            + list(ent["voltages"].values())
            + [ent["soc"], ent["export_counter"], ent["grid_binary"]]
        )
        if usable(e)
    ]
    # Several inverters: their summed sensors and counters, each listed once.
    extra = [e for pairs in ent.get("sum_sensors", {}).values() for e, _ in pairs]
    extra += list(ent.get("export_counters", [])) + list(ent.get("banks", {}))
    for e in extra:
        if usable(e) and e not in entities:
            entities.append(e)
    return entities


def _rows_for_hours(site, ent, hours: list) -> list[dict]:
    """Audit rows for the given hours; HA history fetched in safe chunks."""
    import power_flow

    if not hours:
        return []
    entities = _audit_entities(ent)
    rows = []
    cursor = hours[0]
    end = hours[-1] + timedelta(hours=1)
    while cursor < end:
        chunk_end = min(cursor + timedelta(days=BACKFILL_CHUNK_DAYS), end)
        chunk_hours = [h for h in hours if cursor <= h < chunk_end]
        history = fetch_history(cursor, chunk_end, entities)
        chunk = build_audit_rows(
            history, chunk_hours, site["latitude"], site["longitude"], ent,
            max_charge_kw=site.get("max_charge_kw"),
        )
        # Retain both directions before Recorder purges the original transitions.
        # The signed means and export counter remain the training inputs.
        spans = ((h, h + timedelta(hours=1)) for h in chunk_hours)
        flows = power_flow.intervals(power_flow.power_ports(ent), history, spans)
        for row, flow in zip(chunk, flows, strict=True):
            row.update({"flow_" + key: value for key, value in flow.items()})
        rows.extend(chunk)
        cursor = chunk_end
    return rows


def _read_audit() -> pd.DataFrame:
    return read_audit(DATA)


def read_audit(root: Path) -> pd.DataFrame:
    return _prepared_audit(root / "hourly_audit.jsonl").copy()


@data_store.cached_file()
def _prepared_audit(path: Path) -> pd.DataFrame:
    audit = data_store.read_frame(path)
    # Writers disagree on spelling ("…Z" vs "+00:00"); mixed parses both.
    audit["start_utc"] = pd.to_datetime(audit["start_utc"], utc=True, format="mixed")
    return clear_false_curtailment(audit.set_index("start_utc").sort_index())


def _json_default(v):
    if isinstance(v, (np.floating, np.integer)):
        return float(v)
    if isinstance(v, np.bool_):
        return bool(v)
    return str(v)


def backfill_audit(site, ent, days: float) -> int:
    """Extend the audit backwards up to `days` ago, recorder depth permitting.

    A long-lived Home Assistant already holds weeks of load/PV/SOC history;
    pulling it into the audit lets the quantile models train on day one
    instead of after weeks of passive collection. Idempotent: hours already
    in the audit are never re-fetched. Returns the number of rows added.
    """
    audit_path = DATA / "hourly_audit.jsonl"
    now_hour = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    target = now_hour - timedelta(days=days)
    if data_store.exists(audit_path):
        audit = _read_audit()
        first = audit.index[0]
    else:
        audit = pd.DataFrame()
        first = now_hour
    if first <= target:
        return 0
    hours = list(pd.date_range(target, first - timedelta(hours=1), freq="h"))
    rows = _rows_for_hours(site, ent, hours)
    return _prepend_rows(audit, rows)


def _write_audit(combined: pd.DataFrame) -> None:
    """Write the whole audit file, one JSON object per hour."""
    data_store.write_text(DATA / "hourly_audit.jsonl",
        "".join(
            json.dumps(
                # Same spelling as build_audit_rows ("…Z"), so appends and
                # rewrites never mix timestamp formats in one file.
                {"start_utc": at.isoformat().replace("+00:00", ".000Z"), **row.dropna().to_dict()},
                default=_json_default,
            )
            + "\n"
            for at, row in combined.iterrows()
        ),
    )


def _prepend_rows(audit: pd.DataFrame, rows: list[dict]) -> int:
    """Merge older rows into the audit file (existing hours win)."""
    if not rows:
        return 0
    prepended = pd.DataFrame(rows)
    prepended["start_utc"] = pd.to_datetime(prepended["start_utc"], utc=True)
    combined = pd.concat([prepended.set_index("start_utc"), audit]).sort_index()
    combined = combined[~combined.index.duplicated(keep="last")]
    _write_audit(combined)
    return len(rows)


# -- long-term statistics: months of history beyond the recorder purge -------

SUPERVISOR_WS = "ws://supervisor/core/websocket"
STATISTICS_CHUNK_DAYS = 30
STATISTICS_UNITS = {"power": "W", "energy": "kWh", "temperature": "°C", "voltage": "V"}


async def _ws_request(command: dict, timeout: float = 180):
    """One command over the Supervisor WebSocket proxy; its result."""
    import aiohttp

    async with aiohttp.ClientSession() as session:
        async with session.ws_connect(SUPERVISOR_WS, max_msg_size=0, heartbeat=30) as ws:
            await ws.receive_json(timeout=30)  # auth_required
            await ws.send_json({"type": "auth", "access_token": _token()})
            auth = await ws.receive_json(timeout=30)
            if auth.get("type") != "auth_ok":
                raise PermissionError(f"Home Assistant WebSocket auth failed: {auth.get('type')}")
            await ws.send_json({"id": 1, **command})
            while True:
                message = await ws.receive_json(timeout=timeout)
                if message.get("id") != 1 or message.get("type") != "result":
                    continue
                if not message.get("success"):
                    raise RuntimeError(f"{command['type']} failed: {message.get('error')}")
                return message.get("result")


async def _ws_statistics(start: datetime, end: datetime, ids: list[str]) -> dict:
    """recorder/statistics_during_period over the Supervisor WebSocket proxy."""
    result = await _ws_request(
        {
            "type": "recorder/statistics_during_period",
            "start_time": start.isoformat(),
            "end_time": end.isoformat(),
            "statistic_ids": ids,
            "period": "hour",
            "types": ["mean", "min", "max", "change"],
            "units": STATISTICS_UNITS,
        }
    )
    return result or {}


DISCOVERY_REGISTRY_TIMEOUT_S = 15.0
DISCOVERY_BUDGET_S = 30.0
DISCOVERY_DEVICES_TIMEOUT_S = 5.0


def search_entities() -> dict:
    """Explicit preview only; at most DISCOVERY_BUDGET_S of HA reads in all.

    The entity registry, states and config share the budget. The device
    registry (only for the inverter names) gets what is left of it, at most
    DISCOVERY_DEVICES_TIMEOUT_S, and never fails the search.
    """
    import asyncio

    import aiohttp

    async def preview():
        loop = asyncio.get_running_loop()
        deadline = loop.time() + DISCOVERY_BUDGET_S
        # Total budget includes authentication, reads and parsing. Socket-idle
        # timeouts alone could wait indefinitely on a slow streaming response.
        async with asyncio.timeout_at(deadline):
            registry = await asyncio.wait_for(
                _ws_request({"type": "config/entity_registry/list"}, timeout=10),
                timeout=DISCOVERY_REGISTRY_TIMEOUT_S,
            )
            async with aiohttp.ClientSession() as session:
                async def read(path, seconds):
                    async with session.get(
                        HA_BASE + path, headers={"Authorization": f"Bearer {_token()}"},
                        timeout=aiohttp.ClientTimeout(total=seconds),
                    ) as response:
                        response.raise_for_status()
                        return await response.json()

                rows = await read("/api/states", 10)
                try:
                    core = await read("/api/config", 5)
                except (aiohttp.ClientError, TimeoutError, ValueError):
                    core = None
            if not isinstance(registry, list) or not isinstance(rows, list):
                raise ValueError("Home Assistant returned an invalid registry or state list")
        # Outside the budget's block: its expiry here would cancel the search.
        try:  # only for the inverter names; the search works without it
            devices = await asyncio.wait_for(
                _ws_request({"type": "config/device_registry/list"}, timeout=DISCOVERY_DEVICES_TIMEOUT_S),
                timeout=max(0.0, min(deadline - loop.time(), DISCOVERY_DEVICES_TIMEOUT_S)),
            )
        except Exception:
            devices = None
        states = {s["entity_id"]: s for s in rows if isinstance(s, dict) and s.get("entity_id")}
        return discovery.discover(
            registry, states, core if isinstance(core, dict) else None, devices=devices
        )

    return asyncio.run(preview())


def fetch_statistics(start: datetime, end: datetime, ids: list[str]) -> dict[str, list[dict]]:
    """Hourly long-term statistics {statistic_id: [rows]}; sensors only."""
    import asyncio

    ids = [i for i in ids if str(i or "").strip() and str(i).startswith("sensor.")]
    if not ids:
        return {}
    return asyncio.run(_ws_statistics(start, end, ids))


def shading_map(now=None, *, hourly=None):
    import shading

    opts = options()
    ids = [a["mppt"] for a in shading.arrays(opts) if a.get("mppt")]
    if len(ids) < 2 or len(set(ids)) != len(ids):
        return {"status": "setup"}
    if not data_store.exists(DATA / "hourly_audit.jsonl"):
        return {"status": "empty"}
    for entity in ids:
        unit = ha_get(f"/api/states/{entity}", timeout=5)["attributes"].get("unit_of_measurement")
        if unit not in {"W", "kW"}:
            return {"status": "unit", "sensor": entity}
    now = now or datetime.now(UTC)
    end = now.replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(days=365)
    audit = _read_audit()
    audit = audit.loc[(audit.index >= start) & (audit.index < end)]
    stats = fetch_statistics(start, end, ids)
    if hourly is not None:
        # Export only the configured MPPT inputs used for this map, in W.
        for key in ids:
            hourly[key] = [
                {"start": _stat_hour(row["start"]).isoformat(), "mean": row.get("mean")}
                for row in stats.get(key, [])
            ]
    result = shading.analyze(opts, audit, stats, _stat_hour)
    if result["status"] == "ok":
        result["current_season"] = str(shading.season(pd.Timestamp(now).tz_convert(opts["time_zone"]).month))
    return result


def _stat_hour(value) -> datetime:
    """Statistics row start: epoch milliseconds (new HA) or ISO text (old)."""
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000.0, UTC)
    return datetime.fromisoformat(str(value)).astimezone(UTC)


def statistics_rows(
    stats: dict[str, list[dict]],
    hours: list[datetime],
    ent: dict,
    latitude: float,
    longitude: float,
    max_charge_kw=None,
) -> list[dict]:
    """Audit rows for hours covered by long-term statistics only.

    Power means (converted to W) feed the same kW fields as the recorder
    rows, SOC mean/max become fractions, the export counter's hourly change
    is export_kwh, and the grid-voltage minimum classifies the grid. Binary
    sensors keep no statistics: without a voltage sensor the grid is assumed
    up ("lts_assumed_up") — a few outage hours may then train the load model
    with backup-only consumption, which the next recorder rows outweigh.
    """
    by_entity = {
        entity: {_stat_hour(row["start"]): row for row in rows} for entity, rows in stats.items()
    }

    def stat(entity, key):
        row = by_entity.get(entity, {}).get(current)
        value = None if row is None else row.get(key)
        return float(value) if isinstance(value, (int, float)) and math.isfinite(value) else None

    import pvlib

    if not hours:
        return []
    midpoints = pd.DatetimeIndex(hours) + pd.Timedelta(minutes=30)
    elevations = (
        pvlib.location.Location(latitude, longitude)
        .get_solarposition(midpoints)["apparent_elevation"]
        .to_numpy()
    )
    fingerprint = inverter_set_fingerprint(ent) if "inverters" in ent else None
    voltage_entity = ent["voltages"].get("grid_min_v")
    has_voltage = bool(voltage_entity and by_entity.get(voltage_entity))
    rows = []
    for current, elevation in zip(hours, elevations, strict=True):
        row = {"start_utc": current.isoformat().replace("+00:00", ".000Z")}
        ups_parts = []
        for field in ent["mean_sensors"]:
            parts = []
            for entity, scale in _role_pairs(ent, field):
                manual = _plain_number(entity)
                if manual is not None:
                    parts.append(manual * scale)
                    continue
                value = stat(entity, "mean")
                parts.append(None if value is None else value * scale)
            row[field] = sum_parts(parts)
            if field == "critical_load_kw":
                ups_parts = parts
        soc_mean = site_soc(ent, lambda sensor: stat(sensor, "mean"))
        # Independent hourly peaks need not coincide. Do not infer a full charge.
        soc_max = soc_mean if ent.get("banks") else stat(ent["soc"], "max")
        row["soc_mean"] = None if soc_mean is None else soc_mean / 100.0
        row["soc_max"] = None if soc_max is None else soc_max / 100.0
        changes = [stat(c, "change") for c in configured_export_counters(ent)]
        row["export_kwh"] = (
            sum_parts([None if c is None else max(0.0, c) for c in changes])
            if changes
            else export_without_counter(row.get("grid_power_kw_raw_sign"))
        )
        row["solar_elevation_deg"] = float(elevation)
        if has_voltage:
            low = stat(voltage_entity, "min")
            row["grid_min_v"] = low
            if low is None:
                row["raw_grid_status"], row["grid_quality"] = "unknown", "unknown"
            elif low <= 50.0:
                row["raw_grid_status"], row["grid_quality"] = "outage", "low_grid_voltage"
            else:
                row["raw_grid_status"], row["grid_quality"] = "up", "recorded_up"
        else:
            row["raw_grid_status"], row["grid_quality"] = "up", "lts_assumed_up"
        # Master's own load/PV parts decide whether statistics exist for the hour;
        # a missing extra inverter only blanks the summed fields.
        master_has = [
            stat(_role_pairs(ent, f)[0][0], "mean") is not None
            or _plain_number(_role_pairs(ent, f)[0][0]) is not None
            for f in ("load_kw", "pv_measured_kw")
        ]
        if not any(master_has):
            continue  # no statistics for this hour at all
        _check_ct_backup(row, ent, ups_parts)
        apply_quality_filters(row, max_charge_kw)
        row["split"] = "statistics"
        if fingerprint is not None:
            row["inverter_set"] = fingerprint
        rows.append(row)
    return rows


def backfill_statistics(site, ent, days: float) -> int:
    """Prepend months of long-term statistics before the audit's first hour.

    Idempotent like the recorder backfill: hours already in the audit are
    never replaced. Returns the number of rows added.
    """
    audit_path = DATA / "hourly_audit.jsonl"
    if days <= 0:
        return 0
    now_hour = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    target = now_hour - timedelta(days=days)
    audit = _read_audit() if data_store.exists(audit_path) else pd.DataFrame()
    first = audit.index[0] if len(audit) else now_hour
    if first <= target:
        return 0
    ids = _audit_entities(ent)
    rows: list[dict] = []
    cursor = target
    while cursor < first:
        chunk_end = min(cursor + timedelta(days=STATISTICS_CHUNK_DAYS), first)
        hours = list(pd.date_range(cursor, chunk_end - timedelta(hours=1), freq="h"))
        stats = fetch_statistics(cursor, chunk_end, ids)
        rows.extend(
            statistics_rows(
                stats,
                [h.to_pydatetime() for h in hours],
                ent,
                site["latitude"],
                site["longitude"],
                site.get("max_charge_kw"),
            )
        )
        cursor = chunk_end
    return _prepend_rows(audit, rows)


def _has_target_values(row: dict) -> bool:
    return any(pd.notna(row.get(f)) for f in ("load_kw", "pv_measured_kw"))


def shared_pv_hours(old: str, new: str, start, end) -> list[tuple]:
    """(hour, old kW, new kW) from the recorder, for pv_source.check."""
    pairs = []
    while start < end:
        chunk_end = min(start + timedelta(days=BACKFILL_CHUNK_DAYS), end)
        history = fetch_history(start, chunk_end, [old, new])
        a, b = (gauge_samples(history.get(e, []), 0.001) for e in (old, new))
        while start < chunk_end:
            pairs.append((start, hourly_mean(a, start), hourly_mean(b, start)))
            start += timedelta(hours=1)
    return pairs


def refresh_inverter_set(site, ent, statistics_days: float, recorder_days: float = 14) -> dict:
    """Rebuild audit hours stamped with another inverter set.

    The one place where existing hours are overwritten: hours whose
    `inverter_set` differs from the current fingerprint (a missing field is
    the master-only set) are re-derived from the recorder, then from
    long-term statistics. Hours that cannot be rebuilt keep their values but
    are excluded from load/PV training ("inverter_set"); SOC, grid and
    outage fields stay usable. Returns changed/rebuilt_rows/excluded_rows.
    """
    result = {"changed": False, "rebuilt_rows": 0, "excluded_rows": 0}
    audit = _read_audit()
    target = inverter_set_fingerprint(ent)
    if "inverter_set" in audit:
        stamped = [None if pd.isna(v) else v for v in audit["inverter_set"]]
    else:
        stamped = [None] * len(audit)
    stale = [at for at, value in zip(audit.index, stamped, strict=True) if value != target]
    if not stale:
        return result
    now_hour = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    recorder_from = now_hour - timedelta(days=recorder_days)
    statistics_from = now_hour - timedelta(days=statistics_days)
    # Only the PV sensor was replaced: the load history is still the house's.
    pv_only = len(ent["inverters"]) <= 1 and all(
        value is None or str(value).startswith(pv_source.PREFIX) for value in (*stamped, target)
    )

    def usable(row):
        return pd.notna(row.get("pv_measured_kw")) if pv_only else _has_target_values(row)

    fresh: dict[pd.Timestamp, dict] = {}
    recorder_hours = [h for h in stale if h >= recorder_from]
    for row in _rows_for_hours(site, ent, recorder_hours):
        if usable(row):
            fresh[pd.Timestamp(row["start_utc"])] = row
    remaining = [h for h in stale if h not in fresh and h >= statistics_from]
    if remaining:
        ids = _audit_entities(ent)
        cursor = remaining[0]
        while cursor <= remaining[-1]:
            chunk_end = cursor + timedelta(days=STATISTICS_CHUNK_DAYS)
            hours = [h for h in remaining if cursor <= h < chunk_end]
            if hours:
                stats = fetch_statistics(hours[0], hours[-1] + timedelta(hours=1), ids)
                for row in statistics_rows(
                    stats,
                    [h.to_pydatetime() for h in hours],
                    ent,
                    site["latitude"],
                    site["longitude"],
                    site.get("max_charge_kw"),
                ):
                    if usable(row):
                        fresh[pd.Timestamp(row["start_utc"])] = row
            cursor = chunk_end
    excluded = [h for h in stale if h not in fresh]
    if pv_only:
        for at, row in fresh.items():
            if row.get("load_kw") is None:
                row.update({k: audit.at[at, k] for k in ("load_kw", "critical_load_kw", "load_filter")
                            if k in audit and pd.notna(audit.at[at, k])})
    kept = audit.copy()
    for column in ("load_filter", "pv_filter", "inverter_set"):
        if column not in kept:
            kept[column] = None
        kept[column] = kept[column].astype(object)
    kept.loc[excluded, ["pv_filter"] if pv_only else ["load_filter", "pv_filter"]] = "inverter_set"
    kept.loc[excluded, "inverter_set"] = target  # None: field dropped on write
    kept = kept.drop(index=list(fresh))
    if fresh:
        rebuilt = pd.DataFrame(list(fresh.values()))
        rebuilt["start_utc"] = pd.to_datetime(rebuilt["start_utc"], utc=True, format="mixed")
        kept = pd.concat([kept, rebuilt.set_index("start_utc")]).sort_index()
    _write_audit(kept)
    result = {"changed": True, "rebuilt_rows": len(fresh), "excluded_rows": len(excluded)}
    return result


def bootstrap(opts: dict) -> dict:
    """First start: pull everything Home Assistant already knows.

    Recorder history (full detail, recorder depth) first, then the outage
    journal over the same depth, then long-term statistics for the months
    before. The caller retrains right after, so the very first plan already
    runs on models of this site.
    """
    site = {
        "latitude": opts["latitude"],
        "longitude": opts["longitude"],
        "time_zone": opts["time_zone"],
        "max_charge_kw": opts.get("max_charge_kw"),
    }
    ent = resolve_entities(opts)
    days = float(opts.get("history_backfill_days", 14))
    result: dict = {"at": datetime.now(UTC).isoformat()}
    _, result["recorder_rows"] = update_audit(site, ent, backfill_days=days)
    try:
        result["outage_transitions"] = update_outage_log(ent, hours=max(48.0, days * 24))
    except Exception as error:
        result["outage_error"] = str(error)[:200]
    try:
        result["statistics_rows"] = backfill_statistics(
            site, ent, float(opts.get("history_statistics_days", 365))
        )
    except Exception as error:
        result["statistics_rows"] = 0
        result["statistics_error"] = str(error)[:200]
    return result


def update_audit(site, ent, backfill_days: float = 1.0) -> tuple[pd.DataFrame, int]:
    audit_path = DATA / "hourly_audit.jsonl"
    now_hour = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    if data_store.exists(audit_path):
        audit = _read_audit()
        last = audit.index[-1]
    else:
        # Fresh install: backfill the recorder history so the very first run
        # already trains on real data instead of a 24 h stub.
        audit = pd.DataFrame()
        last = now_hour - timedelta(days=max(1.0, backfill_days))
    if last >= now_hour - timedelta(hours=1):
        return audit, 0
    hours = []
    cursor = last + timedelta(hours=1)
    while cursor < now_hour:
        hours.append(cursor)
        cursor += timedelta(hours=1)
    rows = _rows_for_hours(site, ent, hours)
    data_store.append_jsonl(audit_path, rows)
    appended = pd.DataFrame(rows)
    appended["start_utc"] = pd.to_datetime(appended["start_utc"], utc=True)
    return pd.concat([audit, appended.set_index("start_utc")]).sort_index(), len(rows)


def _last_observation() -> datetime | None:
    """Newest recorded grid observation; makes re-feeding history idempotent."""
    import sqlite3

    database = DATA / "outages.sqlite"
    if not database.exists():
        return None
    try:
        with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as connection:
            row = connection.execute("SELECT MAX(timestamp) FROM outage_observations").fetchone()
    except sqlite3.Error:
        return None
    return datetime.fromisoformat(row[0]) if row and row[0] else None


def _heartbeat_samples(history, ent) -> list[datetime]:
    """Timestamps proving the recorder was alive.

    sensor.time changes every minute; the load power sensor changes in
    practice every few seconds; sun.sun is the last-resort fallback. The
    first candidate with any history wins.
    """
    candidates = ["sensor.time"]
    load = ent.get("mean_sensors", {}).get("load_kw")
    if load:
        candidates.append(load[0])
    candidates.append("sun.sun")
    for candidate in candidates:
        states = history.get(candidate, [])
        if states:
            return sorted(at for at in map(_state_at, states) if at is not None)
    return []


def _grid_carry_rows(series, heartbeats, now) -> list[tuple[datetime, str]]:
    """Hourly carried grid status between transitions.

    Without periodic rows a quiet grid (or one long outage) produces gaps
    larger than max_gap; record_observation_csv then resets to "unknown" and
    the next real outage is recorded interrupted — invisible to the reserve
    statistics. Synthesize one carry row per hour while a known status
    persists, but only where the heartbeat proves the recorder was alive: a
    heartbeat gap > 2 h is real observation loss, and inventing rows there
    would fake knowledge we never had.
    """
    if not series or not heartbeats:
        return []
    beats = sorted(heartbeats)

    def observed(at: datetime) -> bool:
        index = bisect.bisect_right(beats, at)
        return index > 0 and at - beats[index - 1] <= timedelta(hours=2)

    rows = []
    for index, (at, status) in enumerate(series):
        if status == "unknown":
            continue
        end = series[index + 1][0] if index + 1 < len(series) else now
        hour = (at + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
        while hour < end and hour <= now:
            if observed(hour):
                rows.append((hour, status))
            hour += timedelta(hours=1)
    return rows


def update_outage_log(ent, hours: float = 48.0) -> int:
    """Record grid transitions of the last ``hours`` into the outage journal.

    The daily run looks back 48 h; a fresh install (or the backfill button)
    passes the recorder depth so past outages count at once. Long ranges
    are fetched in chunks.
    """
    grid_binary = str(ent.get("grid_binary") or "").strip()
    if not grid_binary:
        return 0
    now = datetime.now(UTC)
    fetch_entities = [grid_binary, "sensor.time", "sun.sun"]
    load = ent.get("mean_sensors", {}).get("load_kw")
    # The load sensor is the heartbeat on sites without sensor.time (sun.sun
    # changes only twice a day): chatty, but read in chunks.
    if load and load[0] not in fetch_entities:
        fetch_entities.append(load[0])
    history: dict[str, list[dict]] = {}
    cursor = now - timedelta(hours=hours)
    if hours <= 48:
        # Routine runs (hourly) only need what is new since the journal's
        # last observation, plus a little overlap for the carry rows.
        last = _last_observation()
        if last is not None:
            cursor = max(cursor, last - timedelta(hours=2))
    while cursor < now:
        chunk_end = min(cursor + timedelta(days=BACKFILL_CHUNK_DAYS), now)
        for entity, states in fetch_history(cursor, chunk_end, fetch_entities).items():
            history.setdefault(entity, []).extend(states)
        cursor = chunk_end
    transitions = grid_status_series(history.get(grid_binary, []))
    carry = _grid_carry_rows(transitions, _heartbeat_samples(history, ent), now)
    # A transition wins over a synthesized carry row at an equal timestamp —
    # it is the actual change. Dict keys keep timestamps unique.
    merged = sorted({**dict(carry), **dict(transitions)}.items())
    cursor_at = _last_observation()
    if cursor_at is not None:
        merged = [sample for sample in merged if sample[0] > cursor_at]
    if merged:
        csv_path = DATA / "grid_observations_tmp.csv"
        with csv_path.open("w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(["timestamp", "status"])
            for at, status in merged:
                writer.writerow([at.isoformat(), status])
        # max_gap is small on purpose: carry rows keep observed periods dense,
        # so a gap > 2 h means the recorder was really blind.
        record_observation_csv(
            DATA / "outages.sqlite", SITE_ID, csv_path, max_gap=timedelta(hours=2)
        )
        csv_path.unlink()
    return len(merged)


def archive_weather(site) -> tuple[pd.DataFrame, str, bool]:
    """Fetch a fresh Open-Meteo vintage; fall back to the newest archived one.

    The fallback is explicit and labelled: when the grid (and with it the WAN
    link) is down, the report still ships, marked with the archive vintage.
    """
    variables = (
        "temperature_2m,shortwave_radiation,direct_normal_irradiance,"
        "diffuse_radiation,cloud_cover,snowfall,snow_depth"
    )
    model = weather_models.selected(site)
    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={site['latitude']}&longitude={site['longitude']}"
        f"&hourly={variables}&past_hours=48&forecast_hours=49&timezone=UTC&timeformat=unixtime"
    )
    params = weather_models.parameters(site)
    if params:
        url += "&" + urllib.parse.urlencode(params)
    if site.get("comparison"):
        # Keep trial downloads separate from the operator's manual archive.
        cache = DATA / f"comparison_{model}.json"
        hour = datetime.now(UTC).strftime("%Y%m%d%H")
        key = [hour, site["latitude"], site["longitude"]]
        try:
            saved = data_store.read_json(cache)
            if saved["key"] == key:
                return _weather_frame(saved["payload"]), hour, False
        except (OSError, ValueError, KeyError):
            pass
        with urllib.request.urlopen(url, timeout=6, context=TLS_CONTEXT) as response:
            payload = json.loads(response.read())
        frame = _weather_frame(payload)
        data_store.write_json(cache, {"key": key, "payload": payload})
        return frame, hour, False
    archive = weather_models.scoped(DATA / "weather_archive", model)
    archive.mkdir(parents=True, exist_ok=True)
    stale = False
    try:
        extended = url.replace(variables, variables + ",cloud_cover_low,cloud_cover_mid,cloud_cover_high")
        try:
            response = urllib.request.urlopen(extended, timeout=30, context=TLS_CONTEXT)
        except urllib.error.HTTPError as error:
            if error.code != 400:
                raise
            response = urllib.request.urlopen(url, timeout=30, context=TLS_CONTEXT)
        with response:
            body = response.read().decode("utf-8")
        received = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        data_store.write_text(archive / f"{received}.json", body)
        payload = json.loads(body)
        prune_weather_archive(archive)
    except OSError:
        files = data_store.json_paths(archive)
        if not files:
            raise
        stale = True
        received = files[-1].stem
        payload = data_store.read_json(files[-1])
    return _weather_frame(payload), received + ".json", stale


def _solcast_get(url: str, api_key: str) -> str:
    request = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=30, context=TLS_CONTEXT) as response:
        return response.read().decode("utf-8")


def _solcast_configured(opts: dict) -> bool:
    return bool(
        str(opts.get("solcast_api_key") or "").strip()
        and solcast.rooftop_ids(opts.get("solcast_rooftop_id"))
    )


def solcast_shadow(opts: dict, starts, now: datetime | None = None, fetch=None) -> dict | None:
    """Solcast's P10/P50/P90 per hour start, logged next to our forecast;
    None unless a key and a rooftop are set. Also an optional input to Ensemble V3."""
    if not _solcast_configured(opts):
        return None
    key = str(opts.get("solcast_api_key") or "").strip()
    roofs = solcast.rooftop_ids(opts.get("solcast_rooftop_id"))
    cache = solcast.cached(
        DATA / solcast.CACHE_FILE,
        now or datetime.now(UTC),
        fetch or _solcast_get,
        key,
        roofs,
        int(opts.get("solcast_daily_calls") or solcast.DEFAULT_DAILY_CALLS),
    )
    return solcast.hourly(cache, starts)


def fetch_ensemble(site) -> dict | None:
    """The Open-Meteo ensemble radiation in force (see ensemble.py), or None."""

    def get(url: str) -> str:
        with urllib.request.urlopen(url, timeout=30, context=TLS_CONTEXT) as response:
            return response.read().decode("utf-8")

    return ensemble.cached_payload(DATA / ensemble.CACHE_FILE, datetime.now(UTC), get, site)


def _weather_frame(payload: dict) -> pd.DataFrame:
    frame = pd.DataFrame(payload["hourly"])
    frame["start_utc"] = pd.to_datetime(frame.pop("time"), unit="s", utc=True)
    return frame.set_index("start_utc").sort_index()


def archived_weather() -> pd.DataFrame | None:
    """The newest stored Open-Meteo snapshot, without asking the internet."""
    archive = weather_models.scoped(DATA / "weather_archive", weather_models.from_data(DATA))
    files = data_store.json_paths(archive)
    if not files:
        return None
    try:
        return _weather_frame(data_store.read_json(files[-1]))
    except (OSError, ValueError, KeyError):
        return None


def forecast_load(
    bundle: LoadQuantileBundle,
    audit: pd.DataFrame,
    starts_plan: pd.DatetimeIndex,
    issue: datetime,
    weather: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Causal 48 h load quantiles: day 1 direct, day 2 recursive.

    The model's 24 h features (load lag/rolling mean, temperature lag) for
    day 2 read day-1 hours, which are still in the future at issue time.
    Left as NaN — a value never seen in training — they degraded day 2 to a
    calendar + lag-168 guess, and day 2 is what drives tonight's charging.
    Day-1 P50 stands in for the missing load actuals, the weather forecast
    for the missing temperatures.

    Temperature gaps (no outdoor sensor, sensor outages) are filled from
    Open-Meteo on the whole grid: the fetch carries past hours, so day 1's
    temp lag reads the recent past too, matching training, which fills the
    same gaps from the previous-runs archive. Observed values always win.
    """
    day1_index = starts_plan[:HORIZON_HOURS]
    day2_index = starts_plan[HORIZON_HOURS:]
    grid = audit.reindex(columns=["temp_air_observed_c", "load_kw"]).apply(
        pd.to_numeric, errors="coerce"
    )
    if "load_filter" in audit:
        # The lags read the same hours the model was trained on
        # (retrain._fit_load): an outage hour's cut load as lag_24 is a value
        # the model never saw, and it pulled the forecast for the same hours
        # of the next day down. Rows kept from another inverter set (a partial
        # sum) are no targets either.
        grid["load_kw"] = learning.actual_series(audit, "load")
    # Complete UTC hourly grid: audit holes (and hours between the last audit
    # row and issue) become NaN rows, so shift(24) means 24 hours. Without it
    # the model rejects the grid and the run silently takes the fallback.
    hours = grid.index.union(starts_plan).tz_convert("UTC")
    grid = grid.reindex(pd.date_range(hours.min(), hours.max(), freq="h"))
    if weather is not None and "temperature_2m" in weather:
        forecast_temp = pd.to_numeric(weather["temperature_2m"], errors="coerce").reindex(grid.index)
        grid["temp_air_observed_c"] = grid["temp_air_observed_c"].fillna(forecast_temp)
        # As-of forecast for the target hour (used by lead-aware bundles that
        # opted into forecast_temperature; ignored by older ones).
        grid["temp_forecast_c"] = forecast_temp
    day1 = bundle.predict(grid.loc[: day1_index[-1]], issue_time=issue).loc[day1_index]
    if not len(day2_index):
        return day1
    grid.loc[day1_index, "load_kw"] = day1["load_p50_kw"].to_numpy()
    day2 = bundle.predict(
        grid, issue_time=issue + pd.Timedelta(hours=HORIZON_HOURS)
    ).loc[day2_index]
    return pd.concat([day1, day2])


WEATHER_ARCHIVE_DAYS = 7  # the archive only backs the offline fallback


def prune_weather_archive(archive: Path, keep_days: float = WEATHER_ARCHIVE_DAYS) -> int:
    """Delete snapshots older than keep_days (hourly runs add 24 a day);
    the newest one always stays. Returns the number removed."""
    files = data_store.json_paths(archive)
    cutoff = datetime.now(UTC) - timedelta(days=keep_days)
    removed = 0
    for path in files[:-1]:
        try:
            received = datetime.strptime(path.stem, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        except ValueError:
            continue  # seeded or foreign files are left alone
        if received < cutoff:
            data_store.remove(path)
            removed += 1
    return removed


def load_outage_events() -> list[OutageEvent]:
    events = []
    path = DATA / "outages.jsonl"
    if data_store.exists(path):
        for line in data_store.read_text(path).splitlines():
            record = json.loads(line)
            events.append(
                OutageEvent(
                    pd.Timestamp(record["start_utc"]).to_pydatetime(),
                    pd.Timestamp(record["end_record_utc"]).to_pydatetime(),
                    "measured",
                    bool(record["interrupted"]),
                )
            )
    events.extend(read_events(DATA / "outages.sqlite", SITE_ID))
    return events


def _score(actual: pd.Series, p10: list, p50: list, p90: list) -> dict | None:
    """Error, bias and P10–P90 coverage of one 24 h forecast against actuals."""
    mask = actual.notna().to_numpy()
    n = int(mask.sum())
    if n == 0:
        return None
    y = actual[actual.notna()].to_numpy(dtype=float)
    mid = np.array(p50, dtype=float)[mask]
    lo = np.array(p10, dtype=float)[mask]
    hi = np.array(p90, dtype=float)[mask]
    return {
        "hours": n,
        "mae_kwh": round(float(np.abs(y - mid).sum()), 2),  # legacy hourly absolute sum
        "mae_kw": round(float(np.abs(y - mid).mean()), 3),
        "total_error_kwh": round(abs(float((mid - y).sum())), 2),
        "bias_kwh": round(float((mid - y).sum()), 2),
        "coverage_pct": (
            round(float(np.mean((y >= lo) & (y <= hi)) * 100), 1)
            if np.isfinite(lo).all() and np.isfinite(hi).all() else None
        ),
    }


def hindsight_import(
    report: dict, audit: pd.DataFrame, starts: pd.DatetimeIndex, opts: dict
) -> float | None:
    return _hindsight(report, audit, starts, opts)[0]


def _hindsight(report, audit, starts, opts):
    """Grid import and cost the same plan would have needed with perfect forecasts.

    Re-solves the day with the measured load and PV, the same starting SOC
    and floors. planned -> hindsight is the cost of forecast error,
    hindsight -> metered is the cost of execution (the inverter or the
    zone translation not following the plan).

    The plan looked 48 h ahead, so the re-solve does too, with the report's
    own forecast standing in for the next day: a 24 h re-solve ends the
    horizon at the day's end, spends the battery differently and showed
    1-3 kWh of "forecast error" even with a perfect forecast.
    """
    field = "critical_load_kw" if load_basis(opts) == "flexible" else "load_kw"
    load = pd.to_numeric(audit[field], errors="coerce").reindex(starts)
    pv = pd.to_numeric(audit["pv_measured_kw"], errors="coerce").reindex(starts)
    soc = pd.to_numeric(audit["soc_mean"], errors="coerce").reindex(starts[:1])
    replay = report.get("replay")
    if load.isna().sum() > 4 or pv.isna().sum() > 4 or (not replay and soc.isna().all()):
        return None, None
    hourly = report["hourly"]
    load = load.fillna(pd.Series(hourly["load_p50_kw"], index=starts))
    pv = pv.fillna(pd.Series(hourly["pv_p50_kw"], index=starts))
    floors = [step["floor_soc"] for step in report["advisory"]["floor_profile"]]
    horizon = starts.append(starts + pd.Timedelta(hours=len(starts)))
    plan = optimize.run_plan(
        horizon,
        list(pv) + (replay["pv_day2"] if replay else list(hourly["pv_p50_kw"])),
        list(load) + (replay["load_day2"] if replay else list(hourly["load_p50_kw"])),
        replay["floors"] if replay else floors * 2,
        float(report["battery_now_pct"]) / 100 if replay else float(soc.iloc[0]),
        [],
        replay["options"] if replay else opts,
    )
    if plan is None or not plan.get("p_grid_kw") or plan.get("floor_relaxed"):
        return None, None
    energy = sum(max(0.0, float(v)) for v in plan["p_grid_kw"][: len(starts)])
    return round(energy, 2), plan.get("cost_plan_day1")


def update_metrics(audit: pd.DataFrame, tz: ZoneInfo, opts: dict | None = None) -> int:
    """Score fully observed past reports against audit actuals, append once."""
    entries = []
    if data_store.exists(METRICS):
        entries = [
            json.loads(line)
            for line in data_store.read_text(METRICS).splitlines()
            if line.strip()
        ]
    scored = {entry["issue_utc"]: entry for entry in entries if "issue_utc" in entry}
    audit_end = audit.index[-1]
    added = 0
    reports_dir = DATA / "shadow_reports"
    for path in data_store.json_paths(reports_dir)[-16:]:
        try:
            report = data_store.read_json(path)
        except (OSError, json.JSONDecodeError):
            continue
        hourly = report.get("hourly")
        previous = scored.get(report["issue_utc"])
        if not hourly or (previous and previous.get("score_version") == 2):
            continue
        starts = pd.DatetimeIndex(pd.to_datetime(hourly["starts_utc"], utc=True))
        if len(starts) != HORIZON_HOURS or starts[-1] > audit_end or starts[0] < audit.index[0]:
            continue  # horizon not fully observed yet
        actual_load = learning.actual_series(audit, "load").reindex(starts)
        actual_pv = learning.actual_series(audit, "pv").reindex(starts)
        entry = {
            "score_version": 2,
            "issue_utc": report["issue_utc"],
            "date": pd.Timestamp(report["issue_utc"]).astimezone(tz).date().isoformat(),
            "load": _score(
                actual_load, hourly["load_p10_kw"], hourly["load_p50_kw"], hourly["load_p90_kw"]
            ),
            "pv": None if report.get("pv_forecast_kwh_24h", {}) is None else _score(
                actual_pv, hourly["pv_p10_kw"], hourly["pv_p50_kw"], hourly["pv_p90_kw"]
            ),
        }
        # Plan vs fact: the optimizer's promised grid import against the meter.
        plan = (report.get("advisory") or {}).get("optimizer") or {}
        plan_grid = plan.get("p_grid_kw")
        if plan_grid and len(plan_grid) >= HORIZON_HOURS:
            actual_import = audit["grid_power_kw_raw_sign"].reindex(starts).clip(lower=0.0)
            if actual_import.notna().all():
                # The night margin is bought on top of the median plan's import.
                margin = ((report.get("advisory") or {}).get("optimizer") or {}).get(
                    "night_margin_kwh", 0.0
                )
                planned = round(
                    sum(max(0.0, float(v)) for v in plan_grid[:HORIZON_HOURS])
                    + float(margin or 0.0),
                    2,
                )
                actual = round(float(actual_import.sum()), 2)
                entry["plan_vs_fact"] = {"planned_grid_kwh": planned, "actual_grid_kwh": actual}
                hindsight = cost = None
                if opts is not None or report.get("replay"):
                    try:
                        hindsight, cost = _hindsight(report, audit, starts, opts)
                    except Exception:
                        hindsight = None
                if not plan.get("floor_relaxed"):
                    entry["savings"] = review.savings(plan, audit.reindex(starts), cost if report.get("replay") else None)
                if hindsight is not None:
                    entry["plan_vs_fact"].update(
                        hindsight_grid_kwh=hindsight,
                        forecast_effect_kwh=round(hindsight - planned, 2),
                        execution_effect_kwh=round(actual - hindsight, 2),
                    )
        if previous:
            entries.remove(previous)
        entries.append(entry)
        added += 1
    if added:
        entries.sort(key=lambda row: row.get("issue_utc", ""))
        data_store.write_text(METRICS,
            "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries),
        )
    return added


def _retrain_note() -> str | None:
    """One notification line when models were retrained in the last hours."""
    state_path = weather_models.scoped(DATA / "retrain_state.json", weather_models.from_data(DATA))
    if not data_store.exists(state_path):
        return None
    try:
        state = data_store.read_json(state_path)
        last = datetime.fromisoformat(state["last_retrain_utc"])
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return None
    if datetime.now(UTC) - last > timedelta(hours=6):
        return None

    def fmt(info: dict) -> str:
        status = info.get("status")
        if status in ("ok", "promoted"):
            return f"обновлена ({info.get('train_rows', '?')} строк)"
        if status == "kept":
            return f"оставлена текущая — {info.get('reason', '')}"
        return f"ошибка: {info.get('error', '?')[:80]}"

    models = state.get("models", {})
    return (
        f"• Переобучение моделей: нагрузка — {fmt(models.get('load', {}))}, "
        f"солнце — {fmt(models.get('pv', {}))}"
    )


RISK_MIN_EVENTS = 3  # outages of the live series before its hours count as risky
RISK_MIN_DAYS = 2.0  # ... spread over at least this many days


def _reserve_line(regime: dict, plan, margin_hours: float, hold_until, autonomy_h: float) -> str:
    """Notification line: outage series or quiet, and what is held for it."""
    if regime["active"]:
        since = regime.get("days_since_last")
        # The first outage of the series may still be going: no ended one yet.
        last = "отключение идёт сейчас" if since is None else f"последнее {since:.1f} дн. назад"
        line = (
            f"• Серия отключений идёт ({last}): "
            f"резерв {plan.reserve_kwh:.1f} кВт·ч — критическая {plan.critical_load_kw:.2f} кВт × "
            f"{plan.duration_hours:.1f} ч"
        )
        if margin_hours:
            line += f" + запас {margin_hours:.0f} ч"
        if hold_until:
            line += f", держится до {hold_until}"
        return line
    since = regime.get("days_since_last")
    quiet = (
        f"отключений не было {since:.0f} дн." if since is not None else "отключений не было"
    )
    if autonomy_h > 0:
        return (
            f"• {quiet.capitalize()} — резерв под отключения не держим; "
            f"минимальная автономия {autonomy_h:.0f} ч ({plan.reserve_kwh:.1f} кВт·ч)"
        )
    return f"• {quiet.capitalize()} — резерв под отключения не держим, только min SOC"


def _tuning_note(tuning: dict | None, margin: float, autotune: bool, series: bool) -> str | None:
    """One notification line: what the replay on the site's history chose."""
    if not tuning or tuning.get("best") is None:
        return None
    # Defense in depth: a foreign/legacy tuning file (string margin names)
    # yields no note instead of crashing the whole run.
    if not isinstance(tuning["best"], (int, float)) or str(tuning["best"]) not in tuning.get(
        "candidates", {}
    ):
        return None
    best = tuning["candidates"][str(tuning["best"])]
    line = (
        f"• Подбор на истории ({tuning['windows']} сут): запас сверх резерва +{float(tuning['best']):.0f} ч "
        f"(недоданная критическая {best['unserved_critical_kwh']:.1f} кВт·ч, "
        f"усечение {best['curtailed_kwh']:.1f} кВт·ч, стоимость {best['net_cost']:.1f})"
    )
    if not autotune:
        return line + " — совет, автонастройка выключена"
    if not series:
        return line + " — сейчас тишина, запас не нужен"
    return line + f" — применён: +{margin:.0f} ч"


def readback_ok(entity: str, expected, step_pct: float) -> bool:
    """Whether the entity now holds the written value.

    Numbers match within half an inverter step (a device may store its own
    rounding of the value, never a whole step off); switch states must be
    exactly "on"/"off" as written.
    """
    try:
        state = ha_get(f"/api/states/{entity}")["state"]
    except Exception:
        return False
    return _matches(state, expected, step_pct)


def _matches(state, expected, step_pct):
    if isinstance(expected, str):
        return str(state) == expected
    try:
        return abs(float(state) - float(expected)) < step_pct / 2.0
    except (TypeError, ValueError):
        return False


def _inverter_flag(flag: dict, entity: str, zone: dict | None, opts: dict) -> dict:
    """The plan's flag item for one inverter's own grid-charge entity."""
    if entity == flag["entity"]:
        return flag  # the master's own entity, read with the plan
    item = {**flag, "entity": entity, "current": zone["grid_charge"], "options": zone["grid_charge_options"]}
    item["target_state"] = adapter.flag_state(item, opts)
    return item


# Inverter memory: what a run writes. Only the zones the plan reaches before
# the next scheduled run, a change of at least one SOC step up or two down,
# and once a zone was written for its period, two steps either way. Runs that
# an event started (the grid, a SOC deviation, an outage in progress) write
# only the outage reserve. The reserve, the BMS calibration and a lowering
# under a grid-charge flag going on are normally written at once. With
# reduce_inverter_writes, reserve raises also wait for their zone to be due
# and raises can wait while the battery has plenty of charge.
WRITE_MARGIN = timedelta(minutes=30)  # a scheduled run may start late
LOWER_STEPS = 2  # a lowering is a saving, not a safety: it waits for two steps
AGAIN_STEPS = 2  # a zone already written for its period moves only this far
AMPLE_MARGIN_PCT = 10.0  # SOC left above a limit that waits, at the next run
RETRY_LIMIT = 2  # unconfirmed sends of one value a day, then wait for tomorrow
# ha-solarman reads the TOU settings every 300 s and until then shows the value
# the command itself set: an earlier recheck would confirm an echo.
RECHECK_AFTER = timedelta(minutes=6)
INVERTER_WRITES = "inverter_writes.json"


@dataclasses.dataclass(frozen=True)
class WriteRules:
    """Which zone changes one run writes (see the constants above).

    due: zones in effect or starting before the next scheduled run.
    period: zone -> its period now (the end of the hours its value governs).
    written: entity (zone number before 0.43.0) -> (period, value) of its
        last confirmed write.
    reserve: zone -> outage-reserve %, normally written at once when below.
    urgent: zones the BMS calibration charges, written at once.
    exhausted: (zone or "flag N", value) sent RETRY_LIMIT times today
        unconfirmed, as stored before 0.43.0.
    scheduled: False for a run an event started.
    failures: "entity|value" -> today's unconfirmed sends.
    ample_pct: a raise up to this SOC waits, the battery stays above it until
        the next run (see ample_pct()); None: no raise waits.
    charge: zones whose value is a grid-charge target: their raise never waits.
    reduce_writes: opt in to delaying raises, including future zones' reserves.
    """

    due: frozenset = frozenset()
    period: dict = dataclasses.field(default_factory=dict)
    written: dict = dataclasses.field(default_factory=dict)
    reserve: dict = dataclasses.field(default_factory=dict)
    urgent: frozenset = frozenset()
    exhausted: frozenset = frozenset()
    scheduled: bool = True
    failures: dict = dataclasses.field(default_factory=dict)
    ample_pct: float | None = None
    charge: frozenset = frozenset()
    reduce_writes: bool = False

    def waits(self, n: int, current: float, target: float) -> bool:
        """Whether raising this zone can wait: the battery has plenty of charge."""
        return (
            self.reduce_writes and self.ample_pct is not None and current < target <= self.ample_pct
            and n not in self.charge and n not in self.urgent
        )


def ample_pct(
    soc_pct: float | None, load_kw: list[float], start: datetime, now: datetime,
    opts: dict, capacity_kwh: float,
) -> float | None:
    """Highest limit (SOC %) the battery stays AMPLE_MARGIN_PCT above until the
    next scheduled run, late by WRITE_MARGIN, with no sun at all; None when
    that cannot be told. load_kw: the high load forecast per hour from start."""
    until = now + timedelta(minutes=replan_minutes(opts)) + WRITE_MARGIN
    hours = math.ceil((until - start) / timedelta(hours=1))
    if soc_pct is None or capacity_kwh <= 0 or len(load_kw) < hours:
        return None
    drain_pct = sum(load_kw[:hours]) / float(opts["discharge_efficiency"]) / capacity_kwh * 100.0
    limit = soc_pct - drain_pct - AMPLE_MARGIN_PCT
    return limit if math.isfinite(limit) else None


def weakest_battery(ent: dict, soc_pct: float, capacity_kwh: float) -> tuple[float | None, float]:
    """(SOC %, usable kWh) that decides whether there is plenty of charge. With
    separate batteries any one may carry the house: the lowest charge and the
    smallest size, None when a charge is unknown."""
    banks = ent.get("banks")
    if not banks:
        return soc_pct, capacity_kwh
    charges = [_state_number(sensor) for sensor in banks]
    smallest = min(banks.values()) * capacity_kwh / sum(banks.values())
    return (None if None in charges else min(charges)), smallest


def write_targets(
    ent: dict,
    programs_by_inverter: dict[int, list[dict]],
    zone_pct: dict[int, int],
    flags: list[dict],
    step_pct: int,
    opts: dict,
    raise_only: bool = False,
    rules: WriteRules | None = None,
    held_commands: list[dict] | None = None,
) -> tuple[list[dict], int]:
    """Writes that bring each listed inverter to the plan, and the count held back.

    One plan: zone_pct (already clamped) and the flags' desired state are the
    same for every inverter; whether to write is decided from that inverter's
    own current value. A full run repairs disagreements on a shared battery
    before applying write savings. Each inverter sets its own grid-charge entity, with its
    own select options (a slave's flag state comes from its zone read).
    raise_only (a plan the optimizer could not make: stand-in targets) holds
    every lowering back. rules (None: every change goes out) hold back what
    the inverter's memory can do without: see WriteRules; a change held for a
    later run counts as deferred, a change too small or a zone not yet due
    does not. A zone whose grid-charge flag is being
    switched on is always written to its plan target, lowering included: the
    flag makes the zone's Batt% a grid-charge target, so a stale higher value
    would be bought from the grid. A raise goes out however small; only a
    lowering needs a whole step. In independent mode every message carries
    the inverter's name.
    programs_by_inverter is keyed by the inverter's position in
    ent["inverters"]: names are labels only and may repeat.
    """
    items: list[dict] = []
    deferred = 0

    shared = ent["topology"] == "independent" and not ent.get("banks") and len(programs_by_inverter) > 1
    zones_by_index = {i: {p["n"]: p for p in zones} for i, zones in programs_by_inverter.items()}
    targets_by_index = {}
    for i, zones in zones_by_index.items():
        entities = ent["inverters"][i]["tou_grid_charge"]
        targets_by_index[i] = [
            _inverter_flag(f, entities[f["n"] - 1], zones.get(f["n"]), opts) for f in flags
        ]
    sync_soc, sync_flags, wait_for_plan = set(), set(), set()
    full_run = rules is None or rules.scheduled
    if shared:
        if full_run:
            for n in zone_pct:
                if len({zones[n]["soc_pct"] for zones in zones_by_index.values()}) > 1:
                    sync_soc.add(n)
        for pos, flag in enumerate(flags):
            n = flag["n"]
            if not full_run and not (n in rules.urgent or (flag.get("for_reserve") and flag["desired"])):
                continue
            # Compare the grid function, not the spelling (switch vs select,
            # with or without generator charging).
            matched = {
                i for i, targets in targets_by_index.items()
                if targets[pos]["current"] == targets[pos]["target_state"]
            }
            if not matched or len(matched) == len(targets_by_index):
                continue
            sync_flags.add(n)
            if flag["desired"]:
                sync_soc.add(n)
                # An already enabled peer keeps its last good charge target
                # on a fallback plan. Do not lower just the other inverters.
                if raise_only and n in zone_pct and any(
                    zones_by_index[i][n]["soc_pct"] > zone_pct[n] for i in matched
                ):
                    wait_for_plan.add(n)

    def hold(inverter: dict, n: int, kind: str) -> None:
        # Preserve the existing deferred counter. The panel also needs the
        # changes skipped because of timing, step size or ample charge.
        if held_commands is not None:
            name = inverter["name"] if ent["topology"] == "independent" else ""
            held_commands.append({"inverter": name, "n": n, "kind": kind})

    for index, inverter in enumerate(ent["inverters"]):
        if index not in programs_by_inverter:
            continue
        prefix = f"{inverter['name']}: " if ent["topology"] == "independent" else ""
        zones = zones_by_index[index]
        charging_on: set[int] = set()  # zones whose flag this pass switches on
        for flag, item in zip(flags, targets_by_index[index], strict=True):
            entity = item["entity"]
            label = f"заряд из сети, зона {flag['n']}"
            wanted = item["target_state"]
            if wanted is None:
                items.append({"prefix": prefix, "n": flag["n"], "error": f"{label}: нет подходящего варианта у {entity}"})
                continue
            if item["current"] == wanted:
                continue
            if flag["n"] in wait_for_plan:
                deferred += 1
                hold(inverter, flag["n"], "flag")
                continue
            attempts = (rules.failures.get(f"{entity}|{wanted}", 0) if rules else 0)
            if rules and (attempts >= RETRY_LIMIT or (f"flag {flag['n']}", wanted) in rules.exhausted):
                items.append({"prefix": prefix, "n": flag["n"], "error": _gave_up(label, wanted)})
                continue
            if rules is not None and flag["n"] not in sync_flags and not (
                (flag.get("for_reserve") and flag["desired"]) or flag["n"] in rules.urgent
            ):
                if not rules.scheduled:
                    deferred += 1
                    hold(inverter, flag["n"], "flag")
                    continue
                if flag["n"] not in rules.due:
                    hold(inverter, flag["n"], "flag")
                    continue
            needs = set()
            if flag["desired"]:
                n = flag["n"]
                soc_entity = inverter["tou_soc"][n - 1]
                target = zone_pct.get(n)
                if target is None:
                    items.append({"prefix": prefix, "n": n, "error": f"{label}: нет цели SOC"})
                    continue
                if rules and target < zones[n]["soc_pct"] and (
                    (n, float(target)) in rules.exhausted
                    or rules.failures.get(f"{soc_entity}|{float(target)}", 0) >= RETRY_LIMIT
                ):
                    items.append({"prefix": prefix, "n": n, "error": _gave_up(label, target)})
                    continue
                charging_on.add(n)
                # Enabling grid charge turns the SOC into a purchase target.
                # Confirm all required lowerings on the shared battery first.
                needs = {
                    ent["inverters"][i]["tou_soc"][n - 1]
                    for i, peer in zones_by_index.items()
                    if (shared or i == index) and peer[n]["soc_pct"] > target
                }
            items.append({
                "inverter": inverter["name"], "prefix": prefix, "n": flag["n"], "label": label,
                "entity": entity, "service": adapter.flag_service(entity, wanted), "expected": wanted,
                **({"needs": needs} if needs else {}),
                "before": item["current"], "prior": attempts,
                "reason": flag["reason"], "reason_en": flag.get("reason_en"),
                "ok": f"заряд из сети зона {flag['n']}: {wanted} ({flag['reason']})",
            })
        for p in programs_by_inverter[index]:
            target = zone_pct.get(p["n"])
            enabling = p["n"] in charging_on
            if target is None or target == p["soc_pct"]:
                continue
            align = p["n"] in sync_soc
            if not enabling and not align and 0 < p["soc_pct"] - target < step_pct:
                hold(inverter, p["n"], "soc")
                continue
            flagged = any(f["n"] == p["n"] and f["desired"] for f in flags)
            if rules is not None and not align and not flagged and rules.waits(p["n"], p["soc_pct"], target):
                hold(inverter, p["n"], "ample")
                continue
            entity = inverter["tou_soc"][p["n"] - 1]
            attempts = rules.failures.get(f"{entity}|{float(target)}", 0) if rules else 0
            if rules and (attempts >= RETRY_LIMIT or (p["n"], float(target)) in rules.exhausted):
                items.append({"prefix": prefix, "n": p["n"], "error": _gave_up(f"зона {p['n']}", target)})
                continue
            if rules is not None and not enabling and not align:
                held = _held_by_rules(rules, p, target, step_pct, entity)
                # Equal settings must not diverge because one inverter wrote
                # this period and another reached the same value earlier.
                if shared and held and rules.scheduled and any(
                    _held_by_rules(rules, p, target, step_pct, other["tou_soc"][p["n"] - 1]) is None
                    for other in ent["inverters"]
                ):
                    held = None
                if held == "deferred":
                    deferred += 1
                if held:
                    hold(inverter, p["n"], "soc")
                    continue
            # A stand-in plan lowers nothing.
            if p["n"] not in charging_on and raise_only and target <= p["soc_pct"]:
                deferred += 1
                hold(inverter, p["n"], "soc")
                continue
            reason = "plan"
            if rules and p["n"] in rules.urgent:
                reason = "bms"
            elif enabling:
                reason = "charging"
            elif rules and p["soc_pct"] < rules.reserve.get(p["n"], 0):
                reason = "reserve"
            items.append({
                "inverter": inverter["name"], "prefix": prefix, "n": p["n"], "label": f"зона {p['n']}",
                "entity": entity, "service": ("number", "set_value", {"entity_id": entity, "value": target}),
                "expected": float(target), "before": p["soc_pct"], "reason": reason, "prior": attempts,
                # A device that ignored a raise of under one step must not read back as written.
                "step": min(1 if shared else step_pct, abs(target - p["soc_pct"])),
                "ok": f"зона {p['n']} ({p['from'][:5]}) {p['soc_pct']:.0f}→{target}%",
            })
    if shared:
        # A known failure (bad option or retry cap) must not split a zone
        # before the first service call. Other zones can proceed.
        blocked = {item["n"] for item in items if "error" in item}
        items = [item for item in items if "error" in item or item["n"] not in blocked]
    return items, deferred


def _held_by_rules(rules: WriteRules, zone: dict, target: float, step_pct: int, entity: str) -> str | None:
    """Why the rules hold this zone change back: "deferred" (a later run
    writes it), "skip" (too small, or the zone is not due yet); None when it
    goes out now."""
    n, current = zone["n"], zone["soc_pct"]
    reserve_raise = target > current and current < rules.reserve.get(n, 0)
    if n in rules.urgent or (reserve_raise and (not rules.reduce_writes or n in rules.due)):
        return None
    period, value = rules.written.get(entity, rules.written.get(n, (None, None)))
    # Already written for this period: only a large change follows, and a
    # lagging inverter (another value than written) is aligned like any zone.
    again = period is not None and period == rules.period.get(n) and abs(value - current) < 0.5
    up, down = (AGAIN_STEPS, max(AGAIN_STEPS, LOWER_STEPS)) if again else (1, LOWER_STEPS)
    if not (target - current >= up * step_pct or current - target >= down * step_pct):
        return "skip"
    if not rules.scheduled:
        return "deferred"
    if n not in rules.due:
        return "skip"
    return None


def _write_state() -> dict:
    try:
        state = data_store.read_json(DATA / INVERTER_WRITES)
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def replan_minutes(opts: dict) -> int:
    """The replan interval in minutes (replan_minutes, 15–600, default 120)."""
    try:
        return min(600, max(15, int(opts.get("replan_minutes", 120))))
    except (TypeError, ValueError):
        return 120


def write_rules(
    state: dict, windows: dict, starts, tz, opts: dict, now: datetime,
    reserve: dict, urgent, scheduled: bool,
) -> WriteRules:
    """This run's WriteRules from the zone windows (optimize.zone_windows)
    and what earlier runs wrote."""
    until = now + timedelta(minutes=replan_minutes(opts)) + WRITE_MARGIN
    due, period = set(), {}
    for n, zone in windows.items():
        if zone is None:
            continue
        hours, in_effect = zone.now
        period[n] = (starts[hours[-1]] + pd.Timedelta(hours=1)).isoformat()
        if in_effect or starts[zone.match] < until:
            due.add(n)
    written = {}
    for key, entry in (state.get("zones") or {}).items():
        try:
            written[int(key) if key.isdigit() else key] = (str(entry["period"]), float(entry["value"]))
        except (KeyError, TypeError, ValueError):
            continue
    today = now.astimezone(tz).date().isoformat()
    retries = state.get("retries") or {}
    exhausted = set()
    failures = {}
    if retries.get("day") == today:
        for key, count in (retries.get("counts") or {}).items():
            what, _, value = key.rpartition("|")
            if "." in what:
                failures[key] = count
            elif count >= RETRY_LIMIT:
                exhausted.add((what, value) if what.startswith("flag") else (int(what), float(value)))
    return WriteRules(
        frozenset(due), period, written, dict(reserve), frozenset(urgent), frozenset(exhausted), scheduled, failures,
        reduce_writes=opts.get("reduce_inverter_writes", False),
    )


def _write_key(item: dict) -> str:
    if item.get("entity"):
        return f"{item['entity']}|{item['expected']}"
    if item["label"].startswith("зона "):
        return f"{item['n']}|{float(item['expected'])}"
    return f"flag {item['n']}|{item['expected']}"


def record_writes(
    state: dict, items: list[dict], confirmed: list[dict], rules: WriteRules, now: datetime, tz
) -> dict:
    """The state after this run's writes: the zones written for their
    period, today's unconfirmed sends, and the sends per local day (14 days)."""
    today = now.astimezone(tz).date().isoformat()
    zones = dict(state.get("zones") or {})
    retries = state.get("retries") or {}
    counts = dict(retries.get("counts") or {}) if retries.get("day") == today else {}
    journal = list(state.get("journal", []))
    total = 0
    for item in items:
        attempts = item.get("attempts", int(bool(item.get("sent"))))
        if not attempts:
            continue
        # A call Home Assistant did not take (a restart) goes into the journal,
        # but neither wears the inverter nor uses up the day's limit.
        sent = attempts if item.get("sent") else 0
        total += sent
        key = _write_key(item)
        ok = item in confirmed
        if ok and item["label"].startswith("зона "):
            zones[item.get("entity", str(item["n"]))] = {
                "period": rules.period.get(item["n"]), "value": float(item["expected"])
            }
        if sent and not ok:
            counts[key] = counts.get(key, 0) + sent
        if not item.get("entity"):
            continue
        for previous in reversed(journal):
            if previous["entity"] == item["entity"]:
                if previous["status"] == "pending":
                    previous["status"] = "superseded"
                break
        journal.append({
            "time": item.get("sent_at", now.isoformat()), "inverter": item["inverter"],
            "entity": item["entity"], "n": item["n"], "before": item["before"],
            "expected": item["expected"], "reason": item["reason"], "reason_en": item.get("reason_en"),
            "attempts": attempts, "step": item.get("step", 1),
            "status": "pending" if ok else "failed",
        })
    days = dict(state.get("days") or {})
    if total:
        days[today] = int(days.get(today, 0)) + total
    days = {day: days[day] for day in sorted(days)[-14:]}
    return {"zones": zones, "retries": {"day": today, "counts": counts}, "days": days,
            "journal": sorted(journal, key=lambda row: row["time"])[-300:]}


def recheck_writes(now: datetime, tz) -> None:
    """Compare every confirmed command with what the entity shows once the
    integration has read the inverter again. Sends nothing and never raises."""
    state = _write_state()
    changed = False
    for row in state.get("journal", []):
        if row["status"] != "pending":
            continue
        sent = datetime.fromisoformat(row["time"])
        if now - sent < RECHECK_AFTER:
            continue
        try:
            observed = ha_get(f"/api/states/{row['entity']}", timeout=5)
            actual = observed["state"]
            if actual in ("unknown", "unavailable", "", None):
                continue
            reported = observed.get("last_reported")
            if reported and datetime.fromisoformat(reported) < sent + RECHECK_AFTER:
                continue  # still the echo of the command
        except (urllib.error.HTTPError, ValueError, KeyError, TypeError):
            continue
        except (OSError, http.client.HTTPException):
            break  # Home Assistant is unreachable: the next tick asks again
        same = _matches(actual, row["expected"], row["step"])
        row.update(status="verified" if same else "changed", observed=actual, checked=now.isoformat())
        changed = True
        retries = state["retries"]
        if retries["day"] == sent.astimezone(tz).date().isoformat():
            key = _write_key(row)
            counts = retries["counts"]
            if same:
                counts.pop(key, None)
            else:
                counts[key] = counts.get(key, 0) + row["attempts"]
    if changed:
        try:
            data_store.write_json(DATA / INVERTER_WRITES, state)
        except OSError:
            pass  # the rows stay pending and are rechecked


def write_counts(state: dict, now: datetime, tz) -> dict:
    """Writes sent to the inverter today and over the last seven days."""
    days = state.get("days") or {}
    today = now.astimezone(tz).date()
    week = {(today - timedelta(days=k)).isoformat() for k in range(7)}
    return {
        "today": int(days.get(today.isoformat(), 0)),
        "week": sum(int(v) for d, v in days.items() if d in week),
    }


def _gave_up(label: str, value) -> str:
    value = f"{value:g}%" if isinstance(value, (int, float)) else str(value)
    return f"{label}: инвертор дважды не принял {value} — повторю завтра"


def execute_writes(
    items: list[dict], step_pct: int, pause_s: float = 3.0, retry: bool = False
) -> tuple[list[dict], list[str]]:
    """Send every write, pause once, read every one back; with retry, resend
    the unconfirmed ones once and read those back after one more pause.

    HTTP 200 only means HA accepted the call. The read-back tolerance stays
    below half of what the write moves the value by (one step at most), so a
    device that ignored it does not read back as written. Nothing is rolled
    back: the next run aligns again. An item with "needs" (a grid-charge flag
    going on over a zone that is being lowered) is sent only after every
    prerequisite SOC write is confirmed. Returns the confirmed items and the errors;
    sent items are marked "sent".
    """
    waiting = [item for item in items if "needs" in item]
    if waiting:
        confirmed, errors = execute_writes(
            [item for item in items if "needs" not in item], step_pct, pause_s, retry
        )
        lowered = {item["entity"] for item in confirmed}
        ready = [item for item in waiting if item["needs"] <= lowered]
        errors += [
            f"{item['prefix']}{item['label']} (не включён: цель зоны не понижена)"
            for item in waiting
            if not item["needs"].issubset(lowered)
        ]
        for item in ready:
            del item["needs"]
        more, more_errors = execute_writes(ready, step_pct, pause_s, retry)
        return confirmed + more, errors + more_errors
    errors: list[str] = []
    pending: list[dict] = []
    for item in items:
        if "error" in item:
            errors.append(item["prefix"] + item["error"])
            continue
        item.update(attempts=1, sent_at=datetime.now(UTC).isoformat())
        try:
            ha_service(*item["service"])
        except Exception:
            errors.append(item["prefix"] + item["label"])
            continue
        item["sent"] = True
        pending.append(item)
    confirmed: list[dict] = []
    for attempt in range(2 if retry else 1):
        if not pending:
            break
        if attempt:
            for item in pending:
                if item.get("prior", 0) + item["attempts"] >= RETRY_LIMIT:
                    continue
                item["attempts"] += 1
                try:
                    ha_service(*item["service"])
                except Exception:
                    pass  # the read-back below reports it
        time.sleep(pause_s)
        missed = []
        for item in pending:
            tolerance = item.get("step", step_pct)
            (confirmed if readback_ok(item["entity"], item["expected"], tolerance) else missed).append(item)
        pending = missed
    errors += [f"{item['prefix']}{item['label']} (запись не подтверждена)" for item in pending]
    return confirmed, errors


def autonomy(
    soc: float, min_soc: float, capacity_kwh: float, discharge_efficiency: float, critical_kw: float
) -> float | None:
    """Hours the battery carries the critical load from now, grid off, no sun."""
    if critical_kw <= 0.05 or capacity_kwh <= 0:
        return None
    return max(0.0, soc - min_soc) * capacity_kwh * discharge_efficiency / critical_kw


GRID_DOWN_LINE = (
    "• Сети нет: в инвертор не пишу — без сети он не смотрит на зоны; "
    "запишу, когда сеть вернётся"
)


def off_grid_line(event, now: datetime) -> str:
    """A stretch without the grid long enough to be the owner's choice."""
    hours = (now - pd.Timestamp(event.start).to_pydatetime()).total_seconds() / 3600
    return (
        f"• Без сети уже {hours:.0f} ч — считаю это работой без сети по выбору "
        "(например, выключен рубильник), а не аварией: в статистику отключений "
        "и в резерв это не попадает"
    )


def outage_now_line(info: dict) -> str:
    """Notification line for the outage in progress."""
    if info["basis"] == "beyond":
        outlook = "дольше всех отключений этой серии — смотрю на час вперёд и пересчитываю"
    elif info["basis"] == "few":
        outlook = f"по самым длинным отключениям серии — ещё до ~{info['remaining_h']:.1f} ч"
    else:
        outlook = (
            f"по этой серии обычно ещё ~{info['remaining_typical_h']:.1f} ч "
            f"(с запасом {info['remaining_h']:.1f} ч)"
        )
    line = (
        f"• ⚠️ Сеть отключена {info['elapsed_h']:.1f} ч: {outlook}. "
        f"Батареи хватит на ~{info['autonomy_h']:.1f} ч"
    )
    if info["enough"]:
        return line + " — хватает."
    return (
        line + f" — не хватает ~{info['shortfall_kwh']:.1f} кВт·ч: снизьте нагрузку примерно "
        f"на {info['cut_kw']:.2f} кВт до возврата сети."
    )


def _ru(value: float) -> str:
    """One decimal with a Russian decimal comma: 2.5 -> "2,5", 2.0 -> "2"."""
    text = f"{value:.1f}".replace(".", ",")
    return text[:-2] if text.endswith(",0") else text


PV_CAPACITY_DAYS = 14
PV_CAPACITY_MARGIN = 1.1


def _pv_capacity_note(audit: pd.DataFrame, configured: dict, issue: datetime) -> str | None:
    """A hint when clean measured PV exceeded the configured arrays (a forgotten
    array?). Only for sites with extra inverters or arrays; kWp from the settings."""
    arrays = configured.get("extra_pv_arrays") or []
    if not (configured.get("extra_inverters") or arrays) or "pv_measured_kw" not in audit:
        return None
    total_kwp = float(configured["panel_kwp"]) + sum(float(a["kwp"]) for a in arrays)
    recent = audit.index >= pd.Timestamp(issue) - pd.Timedelta(days=PV_CAPACITY_DAYS)
    measured = pd.to_numeric(audit["pv_measured_kw"], errors="coerce")
    peak = measured[recent & learning.pv_target_mask(audit)].max()
    if not pd.notna(peak) or peak <= PV_CAPACITY_MARGIN * total_kwp:
        return None
    return (
        f"• ⚠️ Выработка доходила до {_ru(peak)} кВт — больше суммарной мощности полей "
        f"({_ru(total_kwp)} кВтп): возможно, не добавлено поле панелей"
    )


def _inverter_set_line(refresh: dict | None) -> str | None:
    """The history rebuild after an inverter set change, for the summary."""
    if refresh is None:
        return None
    if "error" in refresh:
        return (
            "• Состав инверторов или датчик солнца изменился, но историю пересобрать не удалось — "
            "попробую при следующем расчёте"
        )
    if refresh.get("changed"):
        return (
            f"• Состав инверторов или датчик солнца изменился: история пересобрана за {refresh.get('rebuilt_rows', 0)} ч, "
            f"{refresh.get('excluded_rows', 0)} ч исключены из обучения — прогноз уточнится за несколько дней"
        )
    return None


def compact_zones(targets: list[tuple[int, int]], starts: dict[int, str] | None = None) -> str:
    """Combine consecutive zones with the same SOC target.

    For example, [(1, 20), (2, 10), (3, 10)] reports zone 1 at 20% and
    zones 2–3 at 10%. When starts maps zone numbers to "HH:MM", use time
    windows such as "22:00–06:00 → 20%". Each zone ends when the next starts,
    and the last wraps around to the first.
    """
    targets = sorted(targets)
    parts = []
    i = 0
    while i < len(targets):
        j = i
        while (
            j + 1 < len(targets)
            and targets[j + 1][0] == targets[j][0] + 1
            and targets[j + 1][1] == targets[i][1]
        ):
            j += 1
        first, last, value = targets[i][0], targets[j][0], targets[i][1]
        if starts and first in starts and last in starts:
            end = starts.get(last + 1, starts[min(starts)])
            parts.append(f"{starts[first][:5]}–{end[:5]} → {value}%")
        else:
            parts.append(f"зона {first} → {value}%" if first == last else f"зоны {first}–{last} → {value}%")
        i = j + 1
    return ", ".join(parts)


def calendar_day_totals(starts_utc: pd.DatetimeIndex, tz, load_kw, pv_kw) -> dict:
    """kWh per local calendar day: what is left of today and the whole of tomorrow.

    Hours are picked by the local date of each UTC instant, so a DST day keeps
    its 23 or 25 hours. pv_kw is None when there is no solar forecast.
    """
    dates = starts_utc.tz_convert(tz).date
    out = {}
    for name, day in (("today", dates[0]), ("tomorrow", dates[0] + timedelta(days=1))):
        mask = dates == day
        out[name] = {
            "load": round(float(np.sum(np.asarray(load_kw)[mask])), 1),
            "pv": None if pv_kw is None else round(float(np.sum(np.asarray(pv_kw)[mask])), 1),
        }
    return out


def forecast_lines(totals: dict) -> list[str]:
    """Two plain lines: the rest of today and tomorrow, with the solar balance."""
    def day(label: str, item: dict) -> str:
        line = f"• {label}: дом ≈{_ru(item['load'])} кВт·ч"
        if item["pv"] is None:
            return line + ", прогноза солнца нет"
        line += f", солнце ≈{_ru(item['pv'])} кВт·ч"
        gap = item["load"] - item["pv"]
        if gap >= 0.5:
            line += f" — не хватит ≈{_ru(gap)} кВт·ч, возьмём из батареи и сети"
        elif gap <= -0.5:
            line += f" — излишек солнца ≈{_ru(-gap)} кВт·ч"
        return line

    return [
        day("Сегодня до полуночи", totals["today"]),
        day("Завтра", totals["tomorrow"]),
    ]


def deferred_line(count: int, scheduled: bool = True) -> str:
    """Changes held back: by a run an event started (only the outage reserve
    is written then), or by a plan the optimizer could not make."""
    if not scheduled:
        return (
            f"• Внеплановый расчёт: в инвертор пишу только резерв на отключение; "
            f"изменений ждут планового пересчёта: {count}"
        )
    return (
        f"• Изменений ждут записи: {count}; цели зон понижу, "
        "когда оптимизатор снова рассчитает план"
    )


def held_lines(commands: list[dict]) -> list[str]:
    """Keep the destination visible when only one inverter is waiting."""
    groups = {}
    for command in commands:
        groups.setdefault((command["inverter"], command["kind"]), []).append(str(command["n"]))
    labels = {
        "ample": "Заряда с запасом, пока не поднимаю минимум SOC",
        "soc": "Отложено изменение SOC",
        "flag": "Отложено переключение заряда от сети",
    }
    lines = []
    for (name, kind), zones in groups.items():
        where = "в зоне" if len(zones) == 1 else "в зонах"
        lines.append(f"• {name + ' — ' if name else ''}{labels[kind]} {where} {', '.join(zones)}")
    return lines


def savings_line(savings: float, tariff_enabled: bool) -> str:
    """The optimizer's day-1 saving against the same day with the battery off."""
    if savings < 0.05:
        return "• Батарея за ближайшие 24 ч почти ничего не сэкономит"
    if tariff_enabled:
        return f"• Батарея сэкономит за 24 ч ≈{_ru(savings)} (в ценах вашего тарифа)"
    return f"• Батарея сэкономит за 24 ч ≈{_ru(savings)} кВт·ч покупки из сети"


def _deferrable_line(item: dict) -> str:
    if not item.get("start_local"):
        return f"• {item['name']}: {item.get('reason', 'нет окна')}"
    if not item["sunny"]:
        return (
            f"• {item['name']}: солнечного окна нет, лучшее {item['start_local']}–{item['end_local']} "
            f"(солнце {item['solar_share']:.0%})"
        )
    line = (
        f"• {item['name']}: включить {item['start_local']}–{item['end_local']} "
        f"(на солнце {item['solar_share']:.0%}"
    )
    if item["free_solar_kwh"] >= 0.1:
        line += f", из них {item['free_solar_kwh']:.1f} кВт·ч ушли бы в усечение"
    return line + ")"


def ha_post_state(entity_id: str, state, attributes: dict) -> None:
    """Create/update a Home Assistant state (not a device write)."""
    request = urllib.request.Request(
        f"{HA_BASE}/api/states/{entity_id}",
        data=json.dumps({"state": state, "attributes": attributes}, default=_json_default).encode(),
        headers={"Authorization": f"Bearer {_token()}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30):
        pass


def weather_hour(weather: pd.DataFrame | None, hour) -> dict | None:
    """Weather API values for the hour [hour, hour+1h), as the PV model reads
    them (pv_weather_frame): radiation stamped hour+1h, instants averaged."""
    if weather is None:
        return None
    hour = pd.Timestamp(hour)
    after = hour + pd.Timedelta(hours=1)

    def at(name: str, stamp) -> float | None:
        if name not in weather:
            return None
        value = pd.to_numeric(weather[name], errors="coerce").get(stamp)
        return None if value is None or pd.isna(value) else float(value)

    def mean_of_ends(name: str) -> float | None:
        values = [v for v in (at(name, hour), at(name, after)) if v is not None]
        return round(sum(values) / len(values), 1) if values else None

    radiation = at("shortwave_radiation", after)
    return {
        "irradiance_wm2": None if radiation is None else round(radiation, 1),
        "cloud_cover_pct": mean_of_ends("cloud_cover"),
        "temperature_c": mean_of_ends("temperature_2m"),
    }


def _day_ahead_hour(issue) -> dict | None:
    try:
        return learning.day_ahead(learning.forecast_snapshot(DATA / "forecast_log.jsonl"), issue)
    except Exception:
        return None


def _forecast_sensors(report: dict) -> list[tuple[str, object, dict]]:
    """This hour's forecast, the day-old forecast for it and the weather API
    values, with state_class so HA keeps their hourly statistics for good:
    compare them in a statistics graph with the inverter's own sensors.
    The state changes at each replan (shortly after the hour starts)."""
    hourly = report.get("hourly") or {}
    hour = (hourly.get("starts_utc") or [None])[0]

    def watts(kw) -> object:
        return "unknown" if kw is None else round(float(kw) * 1000.0)

    def first(key: str):
        values = hourly.get(key) or []
        return values[0] if values else None

    def numeric(value) -> object:
        return "unknown" if value is None else value

    power = {"unit_of_measurement": "W", "device_class": "power", "state_class": "measurement"}
    ahead = report.get("day_ahead_hour") or {}
    weather = report.get("weather_hour") or {}
    name = "Solar Reserve: "
    return [
        ("sensor.emhass_shadow_pv_forecast", watts(first("pv_p50_kw")),
         {**power, "hour_start_utc": hour, "friendly_name": name + "солнце, прогноз на этот час"}),
        ("sensor.emhass_shadow_pv_forecast_p10", watts(first("pv_p10_kw")),
         {**power, "hour_start_utc": hour,
          "friendly_name": name + "солнце, пессимистичный прогноз на этот час"}),
        ("sensor.emhass_shadow_load_forecast", watts(first("load_p50_kw")),
         {**power, "hour_start_utc": hour, "friendly_name": name + "нагрузка, прогноз на этот час"}),
        ("sensor.emhass_shadow_pv_forecast_day_ahead", watts(ahead.get("pv_p50_kw")),
         {**power, "issue_utc": ahead.get("issue_utc"),
          "friendly_name": name + "солнце, прогноз на этот час за сутки"}),
        ("sensor.emhass_shadow_load_forecast_day_ahead", watts(ahead.get("load_p50_kw")),
         {**power, "issue_utc": ahead.get("issue_utc"),
          "friendly_name": name + "нагрузка, прогноз на этот час за сутки"}),
        ("sensor.emhass_shadow_weather_irradiance", numeric(weather.get("irradiance_wm2")),
         {"unit_of_measurement": "W/m²", "device_class": "irradiance",
          "state_class": "measurement", "friendly_name": name + "радиация по прогнозу погоды"}),
        ("sensor.emhass_shadow_weather_cloud_cover", numeric(weather.get("cloud_cover_pct")),
         {"unit_of_measurement": "%", "state_class": "measurement",
          "friendly_name": name + "облачность по прогнозу погоды"}),
        ("sensor.emhass_shadow_weather_temperature", numeric(weather.get("temperature_c")),
         {"unit_of_measurement": "°C", "device_class": "temperature",
          "state_class": "measurement", "friendly_name": name + "температура по прогнозу погоды"}),
    ]


def publish_hour_sensors(report: dict, hour) -> list[str]:
    """Move the forecast and weather sensors to ``hour`` between replans.

    Replans run every two hours by default, but the sensors describe the
    current hour: without this every second hour would carry the previous
    hour's forecast into Home Assistant's statistics. Uses the latest plan,
    the forecast log and the stored weather snapshot — nothing is recomputed.
    """
    hourly = report.get("hourly") or {}
    key = pd.Timestamp(hour).isoformat()
    starts = hourly.get("starts_utc") or []
    if key not in starts:
        return []
    index = starts.index(key)
    view = {
        "hourly": {k: v[index:] for k, v in hourly.items() if isinstance(v, list)},
        "day_ahead_hour": _day_ahead_hour(hour),
        "weather_hour": weather_hour(archived_weather(), hour),
    }
    published = []
    for entity_id, state, attributes in _forecast_sensors(view):
        try:
            ha_post_state(entity_id, state, attributes)
            published.append(entity_id)
        except Exception:
            continue
    return published


def publish_sensors(report: dict, flexible: list[dict], tz) -> list[str]:
    """Expose the plan as sensors for the owner's automations; never raises."""
    advisory = report["advisory"]
    outage = advisory.get("outage_now")
    sensors = [
        (
            "sensor.emhass_shadow_floor_soc",
            round(advisory["recommended_floor_soc"] * 100),
            {
                "unit_of_measurement": "%",
                "friendly_name": "Solar Reserve: рекомендуемый пол SOC",
                "profile": [step["floor_soc"] for step in advisory["floor_profile"]],
                "issue_utc": report["issue_utc"],
            },
        ),
        (
            "sensor.emhass_shadow_autonomy_hours",
            advisory["autonomy_hours"] if advisory["autonomy_hours"] is not None else "unknown",
            {"unit_of_measurement": "h", "friendly_name": "Solar Reserve: автономия батареи"},
        ),
        # For the owner's automations during an outage: "on" = the battery
        # will not last the likely rest of it, shed the loads you can.
        (
            "binary_sensor.emhass_shadow_save_battery",
            "on" if outage and not outage["enough"] else "off",
            {
                "friendly_name": "Solar Reserve: экономить батарею",
                "cut_kw": outage["cut_kw"] if outage else 0.0,
                "autonomy_h": outage["autonomy_h"] if outage else None,
            },
        ),
        (
            "sensor.emhass_shadow_outage_remaining_hours",
            outage["remaining_h"] if outage else 0.0,
            {
                "unit_of_measurement": "h",
                "friendly_name": "Solar Reserve: отключение, осталось с запасом",
                "elapsed_h": outage["elapsed_h"] if outage else 0.0,
                "typical_h": outage["remaining_typical_h"] if outage else 0.0,
            },
        ),
        # Filled before the next outage starts, so a message about it can say
        # how long they usually last.
        (
            "sensor.emhass_shadow_outage_stats",
            report["outage_stats"]["week_hours"],
            {
                "unit_of_measurement": "h",
                "friendly_name": "Solar Reserve: без сети за 7 дней",
                **report["outage_stats"],
            },
        ),
    ]
    sensors += _forecast_sensors(report)
    for item in flexible:
        sensors.append(
            (
                f"sensor.emhass_shadow_{item['slug']}_start",
                item.get("start_local") or "unknown",
                {"friendly_name": f"Solar Reserve: {item['name']} — старт", **item},
            )
        )
    published = []
    for entity_id, state, attributes in sensors:
        try:
            ha_post_state(entity_id, state, attributes)
            published.append(entity_id)
        except Exception:
            continue
    return published


def _hardware_note(configured: dict, learned: dict | None, applied: list[str]) -> str | None:
    """One notification line: what the data says about the hardware."""
    if not learned:
        return None
    facts = []
    battery = learned.get("battery") or {}
    if battery.get("status") == "ok":
        facts.append(
            f"ёмкость {battery['capacity_kwh']:.1f} кВт·ч (в настройках {configured['capacity_kwh']}),"
            f" КПД цикла {battery['round_trip_efficiency']:.0%}"
        )
    geometry = learned.get("pv_geometry")
    if geometry and geometry.get("reliable"):
        facts.append(
            f"панели {geometry['kwp']:.1f} кВтп, наклон {geometry['tilt_deg']:.0f}°, "
            f"азимут {geometry['azimuth_deg']:.0f}°"
        )
    elif geometry and geometry.get("skipped"):
        facts.append(
            "ориентация панелей берётся из настроек: "
            "по сумме нескольких полей или инверторов её нельзя оценить"
        )
    elif geometry:
        facts.append(f"ориентация панелей пока не определена ({geometry.get('reason')})")
    limits = learned.get("limits") or {}
    if limits.get("max_charge_kw"):
        facts.append(f"заряд до {limits['max_charge_kw']:.1f} кВт")
    if not facts:
        return None
    line = "• Железо по данным: " + "; ".join(facts)
    if configured.get("autotune"):
        line += " — применено: " + (", ".join(applied) if applied else "нечего менять")
    else:
        line += " (только совет, автонастройка выключена)"
    return line


STAGE_NAMES = {
    "snow": ("снег на панелях", "snow on the panels"),
    "nowcast": ("поправка по текущей выработке", "nowcast"),
}


def _pv_checks_note(
    checks: dict | None, ensemble_model: dict | None, solcast_model: dict | None = None
) -> str | None:
    """One notification line when a PV correction is off, the ensemble widens
    or Solcast is blended in."""
    parts = []
    for name, info in (checks or {}).items():
        if info and not info.get("on", True) and name in STAGE_NAMES:
            change = info.get("change")
            worse = f" (ухудшала прогноз на {change:.0%})" if change is not None else ""
            parts.append(f"«{STAGE_NAMES[name][0]}» выключена{worse}")
    if (ensemble_model or {}).get("status") == "on":
        parts.append(f"разброс ансамбля расширяет полосу P10–P90 (точнее на {ensemble_model['gain']:.0%})")
    if (solcast_model or {}).get("status") == "on" and solcast_model.get("early"):
        parts.append("пока идёт обучение, Solcast может только снизить прогноз")
    elif (solcast_model or {}).get("status") == "on":
        parts.append(
            f"прогноз смешан с Solcast (доля Solcast {solcast_model['weight']:.0%}, "
            f"точнее на {solcast_model['gain']:.0%})"
        )
    return "• Проверка поправок солнца: " + "; ".join(parts) if parts else None


def _self_learning_note(calibrations: dict, drift: dict) -> str | None:
    """One notification line on the active forecast self-correction."""
    parts = []
    load = calibrations.get("load")
    if load is not None and load.active:
        day_shift = sum(load.hourly)
        parts.append(
            f"нагрузка {day_shift:+.1f} кВт·ч/сутки, коридор ×{load.scale_lo:.2f}/×{load.scale_hi:.2f}"
        )
    if not parts and not (drift or {}).get("drift"):
        return None
    line = "• Самокоррекция прогноза: " + ("; ".join(parts) if parts else "ещё копит данные")
    if (drift or {}).get("drift"):
        line += " — дрейф (" + ", ".join(drift["reasons"]) + "), переобучение раньше срока"
    return line


def _plan_vs_fact_note() -> str | None:
    """One notification line comparing yesterday's promised vs metered import."""
    if not data_store.exists(METRICS):
        return None
    try:
        entries = [
            json.loads(line)
            for line in data_store.read_text(METRICS).splitlines()
            if line.strip()
        ]
    except (OSError, json.JSONDecodeError):
        return None
    for entry in reversed(entries):
        pvf = entry.get("plan_vs_fact")
        if pvf:
            delta = pvf["actual_grid_kwh"] - pvf["planned_grid_kwh"]
            line = (
                f"• План vs факт ({entry['date']}): импорт из сети по плану "
                f"{pvf['planned_grid_kwh']} кВт·ч, по счётчику {pvf['actual_grid_kwh']} кВт·ч "
                f"({delta:+.1f})"
            )
            if "forecast_effect_kwh" in pvf:
                line += (
                    f": из-за прогноза {pvf['forecast_effect_kwh']:+.1f}, "
                    f"из-за исполнения {pvf['execution_effect_kwh']:+.1f}"
                )
            return line
    return None


SOC_FALLBACK_MAX_AGE = pd.Timedelta(hours=3)


def _state_number(entity: str) -> float | None:
    """A numeric entity state, or None when unavailable/unknown/unreadable."""
    try:
        value = float(ha_get(f"/api/states/{entity}")["state"])
    except (OSError, KeyError, TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def site_soc(ent: dict, read) -> float | None:
    """SOC in percent. Only a complete set represents the energy available."""
    banks = ent.get("banks") or {ent["soc"]: 1}
    energy = 0.0
    for sensor, capacity in banks.items():
        value = _finite(read(sensor))
        if value is None or not 0 <= value <= 100:
            return None
        energy += value * capacity
    return energy / sum(banks.values())


def inverter_state(
    ent: dict, audit: pd.DataFrame, issue: datetime
) -> tuple[str, list[dict], list[str]]:
    """Battery SOC (percent, as a string) and the TOU zone layout.

    An inverter that drops off Wi-Fi reports "unavailable" for every entity
    at once; float() on it used to abort the whole run, so there was no plan
    at all. Stand-ins instead: SOC from the audit's last hours, the zone
    layout from the last report (owners rarely move zone times). Each
    stand-in adds a note; with any note the run writes nothing.
    Raises RuntimeError only when no stand-in exists either.
    """
    notes: list[str] = []
    soc = site_soc(ent, _state_number)
    if soc is None and ent.get("banks"):
        raise RuntimeError("Нет достоверного SOC всех АКБ. Расчёт и запись остановлены.")
    if soc is None:
        recent = pd.to_numeric(audit.get("soc_mean"), errors="coerce").dropna()
        recent = recent[recent.index >= pd.Timestamp(issue) - SOC_FALLBACK_MAX_AGE]
        if recent.empty:
            raise RuntimeError(f"SOC батареи ({ent['soc']}) недоступен, и в аудите нет свежего значения")
        soc = float(recent.iloc[-1]) * 100.0
        notes.append(f"SOC батареи ({ent['soc']}) недоступен — взят из аудита за {recent.index[-1]:%H:%M} UTC")
    programs = []
    missing = []
    if not ent["tou_soc"]:
        notes.append("зоны недоступны (шаблоны зон не заданы или неверны)")
    for n, (soc_entity, time_entity) in enumerate(
        zip(ent["tou_soc"], ent["tou_time"], strict=True), start=1
    ):
        zone_soc = _state_number(soc_entity)
        try:
            start = str(ha_get(f"/api/states/{time_entity}")["state"])
        except (OSError, KeyError, TypeError):
            start = ""
        if zone_soc is None or start in ("", "unavailable", "unknown"):
            missing.append(n)
        programs.append({"n": n, "from": start, "soc_pct": zone_soc})
    if missing:
        last = _last_report_programs(len(programs))
        if last is None:
            raise RuntimeError(f"зоны инвертора {missing} недоступны, и нет прошлого отчёта с их настройками")
        programs = last
        notes.append(f"зоны инвертора {missing} недоступны — взяты настройки из прошлого отчёта")
    return f"{soc:g}", programs, notes


def _read_zones(inverter: dict) -> tuple[list[dict], list[int], list[int]]:
    """Live zone layout of one inverter (with its grid-charge flags, when it
    has them) and the numbers of zones with an unreadable zone or flag."""
    programs, missing, flag_missing = [], [], []
    for n, (soc_entity, time_entity) in enumerate(
        zip(inverter["tou_soc"], inverter["tou_time"], strict=True), start=1
    ):
        zone_soc = _state_number(soc_entity)
        try:
            start = str(ha_get(f"/api/states/{time_entity}")["state"])
        except (OSError, KeyError, TypeError):
            start = ""
        if zone_soc is None or start in ("", "unavailable", "unknown"):
            missing.append(n)
        program = {"n": n, "from": start, "soc_pct": zone_soc}
        if inverter["tou_grid_charge"]:
            try:
                state = ha_get(f"/api/states/{inverter['tou_grid_charge'][n - 1]}")
                program["grid_charge"] = str(state["state"])
                program["grid_charge_options"] = list((state.get("attributes") or {}).get("options") or [])
            except (OSError, KeyError, TypeError):
                program["grid_charge"] = ""
            if program["grid_charge"] in ("", "unavailable", "unknown"):
                flag_missing.append(n)
        programs.append(program)
    return programs, missing, flag_missing


def inverter_programs(ent: dict) -> tuple[dict[int, list[dict]], list[str]]:
    """Every inverter's live zones by its position in ent["inverters"], plus
    notes (independent topology). Names are labels only and may repeat.

    No stand-ins: an unreadable zone or grid-charge flag is a note, flags
    must be set on every inverter or none, and zone start times must equal
    the master's, since the add-on only writes zone SOCs and flags. An
    inverter without zone templates (options saved outside the panel) is
    an unreadable-zones note too.
    """
    by_index: dict[int, list[dict]] = {}
    notes: list[str] = []
    for index, inverter in enumerate(ent["inverters"]):
        programs, missing, flag_missing = _read_zones(inverter)
        by_index[index] = programs
        if not inverter["tou_soc"]:
            notes.append(f"{inverter['name']}: зоны недоступны (шаблоны зон не заданы или неверны)")
        if missing:
            notes.append(f"{inverter['name']}: зоны {missing} недоступны")
        if len(flag_missing) == 1:
            notes.append(f"{inverter['name']}: флаг заряда из сети, зона {flag_missing} недоступен")
        elif flag_missing:
            notes.append(f"{inverter['name']}: флаг заряда из сети, зоны {flag_missing} недоступны")
    if len({bool(i["tou_grid_charge"]) for i in ent["inverters"]}) > 1:
        # The save check forbids it; options edited elsewhere skip that check.
        notes.append("шаблон флага заряда из сети задан не у всех инверторов")
    master = ent["inverters"][0]
    master_zones = by_index[0]
    unreadable = ("", "unavailable", "unknown")
    for index, inverter in enumerate(ent["inverters"][1:], start=1):
        for mine, theirs in zip(master_zones, by_index[index]):
            if mine["from"] in unreadable or theirs["from"] in unreadable:
                continue
            a, b = mine["from"][:5], theirs["from"][:5]
            if a != b:
                notes.append(f"зона {mine['n']}: {a} у {master['name']}, {b} у {inverter['name']}")
    return by_index, notes


INVERTER_CHECKS = "inverter_checks.json"
SOC_DIVERGENCE_PP = 3.0
SOC_POLL_LAG_H = 5 / 60  # two inverters' SOC sensors are read up to this far apart


def inverter_report(
    opts: dict, ent: dict, notes: list[str], master_notes: list[str]
) -> list[dict]:
    """Per-inverter status for the report: availability, notes, live summed readings.

    master_notes are the master's stand-in notes (it is then unavailable).
    A note that names no inverter (zone-time mismatch, SOC divergence, an
    invalid set) blocks every write: each non-master inverter shows it.
    """
    extras = opts.get("extra_inverters") or []
    prefixes = tuple(f"{inverter['name']}:" for inverter in ent["inverters"])
    shared = [n for n in notes if n not in master_notes and not n.startswith(prefixes)]
    result = []
    for index, inverter in enumerate(ent["inverters"]):
        mine = [n for n in notes if n.startswith(f"{inverter['name']}:")]
        source = opts if index == 0 else extras[index - 1]
        values: dict[str, float | None] = {}
        for field in SUMMED_FIELDS:
            key, scale = MEAN_SENSOR_FIELDS[field]
            entity = str(source.get(key) or "").strip()
            manual = _plain_number(entity)
            reading = manual if manual is not None else (_state_number(entity) if entity else None)
            values[field] = None if reading is None else round(reading * scale, 4)
        result.append(
            {
                "name": inverter["name"],
                **({"capacity_kwh": ent["banks"][inverter["soc"]], "soc_pct": _state_number(inverter["soc"])}
                   if ent.get("banks") else {}),
                "available": not mine and not (index == 0 and master_notes),
                "notes": mine + (shared if index else []),
                "values": values,
            }
        )
    return result


def pv_arrays_report(opts: dict, at: datetime | None = None) -> list[dict]:
    first = {
        "name": opts.get("panel_name") or settings_lists.MASTER_ARRAY_NAME,
        "kwp": float(opts["panel_kwp"]),
        "tilt_deg": float(opts["panel_tilt_deg"]),
        "azimuth_deg": float(opts["panel_azimuth_deg"]),
    }
    rows = [
        first,
        *(
            {
                "name": a["name"],
                "kwp": float(a["kwp"]),
                "tilt_deg": float(a["tilt_deg"]),
                "azimuth_deg": float(a["azimuth_deg"]),
            }
            for a in opts.get("extra_pv_arrays") or []
        ),
    ]
    if (at is not None and opts.get("latitude") is not None and opts.get("longitude") is not None
            and any(a.get("tilt_schedule") for a in pv_periods.arrays(opts))):
        for row, plane in zip(rows, _pv_planes(opts), strict=True):
            if plane.tilt_schedule:
                # Keep the editor available for invalid direct Supervisor edits.
                try:
                    row["tilt_deg"] = float(plane.tilt_at(pd.DatetimeIndex([at])).iloc[0])
                except (ValueError, KeyError):
                    continue
    return rows


def _battery_power_kw(ent: dict) -> float | None:
    """Current battery power of the whole set (kW, raw sign); None when any part is unknown."""
    parts = []
    for entity, scale in ent["sum_sensors"]["battery_power_kw_raw_sign"]:
        manual = _plain_number(entity)
        reading = manual if manual is not None else (_state_number(entity) if entity else None)
        parts.append(None if reading is None else reading * scale)
    return sum_parts(parts)


def shared_battery_check(ent: dict, capacity_kwh: float) -> list[str]:
    """Warn when the inverters' SOCs keep disagreeing: probably separate batteries.

    The sensors are polled at different moments: at high battery power the
    SOC moves between two reads, so the tolerance grows with it. With the
    battery power unknown the check skips this run (counter unchanged).
    """
    master = ent["inverters"][0]
    master_soc = _state_number(master["soc"]) if master["soc"] else None
    if master_soc is None:
        return []
    readable = []
    for inverter in ent["inverters"][1:]:
        value = _state_number(inverter["soc"]) if inverter["soc"] else None
        if value is not None:
            readable.append(value)
    if not readable:
        return []
    power_kw = _battery_power_kw(ent)
    if power_kw is None or capacity_kwh <= 0:
        return []
    tolerance = SOC_DIVERGENCE_PP + abs(power_kw) / capacity_kwh * 100.0 * SOC_POLL_LAG_H
    diverging = [v for v in readable if abs(v - master_soc) > tolerance]
    path = DATA / INVERTER_CHECKS
    try:
        count = int(data_store.read_json(path)["divergent_runs"])
    except (OSError, ValueError, KeyError, TypeError):
        count = 0
    count = count + 1 if diverging else 0
    try:
        data_store.write_json(path, {"divergent_runs": count})
    except Exception as exc:  # a lost counter only delays the warning by a run
        _failure(exc)
    if count < 2:
        return []
    return [f"похоже, батареи раздельные: SOC {master_soc:g}% и {v:g}%" for v in diverging]


def _last_report_programs(count: int) -> list[dict] | None:
    for path in reversed(data_store.json_paths(DATA / "shadow_reports")):
        try:
            programs = data_store.read_json(path)["advisory"]["programs"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if len(programs) == count:
            return [{"n": p["n"], "from": p["from"], "soc_pct": float(p["soc_pct"])} for p in programs]
    return None


def _failure(exc: BaseException) -> str:
    """Short, report-safe reason of a degraded step; the traceback goes to the add-on log."""
    import traceback

    traceback.print_exception(exc)
    return f"{type(exc).__name__}: {exc}"[:300]


def outage_load_observations(audit: pd.DataFrame) -> list[LoadObservation]:
    """Critical load measured during outages, for sizing the outage reserve.

    Rows kept from another inverter set (load_filter "inverter_set") hold
    only part of today's sum: they would undersize the reserve.
    """
    return [
        LoadObservation(at.to_pydatetime(), float(row["critical_load_kw"]))
        for at, row in audit.iterrows()
        if row["grid_quality"] in ("recorded_outage", "low_grid_voltage")
        and pd.notna(row["critical_load_kw"])
        and row.get("load_filter") != "inverter_set"
    ]


def cold_start_kw(audit: pd.DataFrame) -> float:
    """Load kept by the minimum-autonomy reserve: 0.9 quantile of critical load.

    Rows kept from another inverter set (load_filter "inverter_set") hold
    only part of today's sum: they would undersize the reserve.
    """
    rows = audit
    if "load_filter" in audit:
        rows = audit[audit["load_filter"] != "inverter_set"]
    critical = rows["critical_load_kw"].dropna()
    return float(critical.quantile(0.9)) if len(critical) else 0.5


def _fallback_load_prediction(audit: pd.DataFrame, starts: pd.DatetimeIndex, tz) -> pd.DataFrame:
    """Persistence forecast for fresh installs before the models exist.

    Same-local-hour mean of clean audit history of the SAME weekday — a
    commercial object's weekend dip must not dilute the weekday average.
    A weekday+hour seen fewer than two times falls back to the all-days
    same-hour mean, then to the overall mean; a flat 0.5 kW when there is
    no history at all. Bands are deliberately wide (±40/50 %) so downstream
    planning stays conservative until LightGBM takes over.
    """
    hist = learning.actual_series(audit, "load").dropna()
    if len(hist):
        local = hist.index.tz_convert(tz)
        groups = [local.day_of_week, local.hour]
        by_weekday_hour = hist.groupby(groups).mean()
        weekday_seen = hist.groupby(groups).count()
        by_hour = hist.groupby(local.hour).mean()

        def expected(stamp) -> float:
            here = stamp.tz_convert(tz)
            key = (here.day_of_week, here.hour)
            if weekday_seen.get(key, 0) >= 2:
                return float(by_weekday_hour[key])
            return float(by_hour.get(here.hour, np.nan))

        p50 = np.array([expected(s) for s in starts])
        p50 = np.where(np.isnan(p50), float(hist.mean()), p50)
    else:
        p50 = np.full(len(starts), 0.5)
    return pd.DataFrame(
        {
            "load_p10_kw": p50 * 0.6,
            "load_p50_kw": p50,
            "load_p90_kw": p50 * 1.5,
        },
        index=starts,
    )


# Directory of the PV model. v2: inputs aligned to the measured hour
# (pv_weather_frame); a v1 bundle learned the one-hour lag and is not reused.
PV_MODEL = "pv_quantiles_v2"
ECMWF_MODEL = "pv_ecmwf_v1"
HALF_HOUR = pd.Timedelta(minutes=30)


def pv_weather_frame(
    geometry: PvGeometry, weather: pd.DataFrame, hours: pd.DatetimeIndex, suffix: str = ""
) -> pd.DataFrame:
    """PV model inputs for the hourly means [H, H+1), indexed at mid-hour.

    Open-Meteo radiation stamped T is the mean over the PRECEDING hour
    [T-1h, T), so the hour starting at H takes the radiation stamped H+1h;
    cloud cover and temperature are instants, so it takes the mean of the
    values at H and H+1h. The sun position of the transposition — and the
    model's clear-sky denominator, through the index — sit at H+30 min.
    Reading radiation stamped H instead (before v2) fed every hour the sun
    of the hour before: a winter morning hour producing 2.8 kW got an almost
    dark forecast. Callers map predictions back by position.
    """
    hours = pd.DatetimeIndex(hours)
    middle = hours + HALF_HOUR
    after = hours + pd.Timedelta(hours=1)

    def at(name: str, stamps: pd.DatetimeIndex) -> pd.Series:
        values = pd.to_numeric(weather[name + suffix], errors="coerce").reindex(stamps)
        return pd.Series(values.to_numpy(dtype=float), index=middle)

    def mean_of_ends(name: str) -> pd.Series:
        return pd.concat([at(name, hours), at(name, after)], axis=1).mean(axis=1)

    poa = plane_power_kw(
        geometry,
        middle,
        at("shortwave_radiation", after),
        at("direct_normal_irradiance", after),
        at("diffuse_radiation", after),
    )
    frame = pd.DataFrame(
        {
            "pv_measured_kw": np.nan,
            "poa_forecast_kw": poa,
            "cloud_cover_pct": mean_of_ends("cloud_cover"),
            "temp_air_c": mean_of_ends("temperature_2m"),
        },
        index=middle,
    )
    for name in pv_lab.WEATHER_FEATURES:
        if name + suffix in weather:
            frame[name] = mean_of_ends(name) if name.startswith("cloud") else at(name, after)
    return frame


def _pv_planes(opts: dict, estimated_from_data: bool = False) -> tuple[PvGeometry, ...]:
    return tuple(
        PvGeometry(
            float(opts["latitude"]),
            float(opts["longitude"]),
            float(a["tilt_deg"]),
            float(a["azimuth_deg"]),
            float(a["kwp"]),
            estimated_from_data=estimated_from_data,
            tilt_changes=tilt.changes(opts, a),
            tilt_schedule=a.get("tilt_schedule") or "",
            time_zone=(opts.get("time_zone") or "UTC") if a.get("tilt_schedule") else "UTC",
        )
        for a in pv_periods.arrays(opts)
    )


def refresh_tilts(bundle, opts):
    """A confirmation changes physical inputs without replacing the fitted trees."""
    if any((a.get("tilt_schedule") or "").startswith("manual:") for a in pv_periods.arrays(opts)):
        bundle.geometry = site_pv_geometry(opts, estimated_from_data=bundle.geometry.estimated_from_data)


def site_pv_geometry(opts: dict, estimated_from_data: bool = False) -> PvGeometry | PvArrays:
    """Array 1 from the panel settings plus every extra array of the site."""
    planes = _pv_planes(opts, estimated_from_data)
    return planes[0] if len(planes) == 1 else PvArrays(planes)


def _fallback_pv_forecast(
    starts: pd.DatetimeIndex, opts: dict, weather: pd.DataFrame | None
) -> tuple[list, list, list]:
    """Start with cloud cover and refine the hourly shape with irradiance."""
    try:
        geometry = site_pv_geometry(opts)
        clearsky = clear_sky_power_kw(geometry, starts + HALF_HOUR).to_numpy()
    except Exception:
        zeros = [0.0] * len(starts)
        return zeros, zeros, zeros
    if weather is not None and "cloud_cover" in weather:
        cloud_at = pd.to_numeric(weather["cloud_cover"], errors="coerce")
        cloud = np.nanmean(
            np.vstack(
                [
                    cloud_at.reindex(starts).to_numpy(dtype=float),
                    cloud_at.reindex(starts + pd.Timedelta(hours=1)).to_numpy(dtype=float),
                ]
            ),
            axis=0,
        )
        factor = np.where(np.isnan(cloud), 0.5, 1.0 - 0.75 * cloud / 100.0)
    else:
        factor = np.full(len(starts), 0.5)
    base = clearsky * factor
    p50 = base.copy()
    radiation = ("shortwave_radiation", "direct_normal_irradiance", "diffuse_radiation")
    if weather is not None and all(key in weather for key in radiation):
        # Radiation stamped H+1 is the mean over [H, H+1). Missing hours
        # keep the original cloud estimate, including its conservative P10.
        values = weather.reindex(starts + pd.Timedelta(hours=1))[list(radiation)]
        values = values.apply(pd.to_numeric, errors="coerce")
        values.index = starts + HALF_HOUR
        physical = plane_power_kw(geometry, values.index, *(values[k] for k in radiation)).to_numpy()
        valid = (clearsky > 0) & (values >= 0).all(axis=1).to_numpy() & np.isfinite(physical)
        p50[valid] = (base[valid] + np.clip(physical[valid], 0, geometry.kwp)) / 2
        # Until the site has a model, never budget more solar energy than
        # before for the remaining hours of each local day.
        dates = starts.tz_convert(opts.get("time_zone") or "UTC").date
        for day in np.unique(dates):
            hours = valid & (dates == day)
            total = p50[hours].sum()
            if total > base[hours].sum():
                p50[hours] *= base[hours].sum() / total
    p10 = np.minimum(base, p50) * 0.3
    # Never below the median: under a clear sky the median is the full
    # clear-sky value, and an optimistic scenario under it would make the
    # economy priority size the night charge for less sun than balanced.
    p90 = np.maximum(clearsky * 0.85, p50)
    return list(p10), list(p50), list(p90)


def _clamp_soh(value: float) -> float:
    """Percent or fraction in, fraction in [0.4, 1] out.

    Clamped so a glitchy sensor (or a typo) cannot zero out the reserve.
    """
    return min(1.0, max(0.4, value / 100.0 if value > 1.5 else value))


def _battery_soh(opts: dict) -> tuple[float, str]:
    """State of health: the option accepts an entity id OR a plain number.

    "99"/"0.95" are used as-is (manual), "sensor.inverter_battery_soh" is
    read from Home Assistant, empty means "assume a fresh 100 % pack".
    """
    raw = str(opts.get("entity_battery_soh") or "").strip()
    if not raw:
        return 1.0, "default"
    try:
        return _clamp_soh(float(raw)), "manual"
    except ValueError:
        pass
    try:
        return _clamp_soh(float(ha_get(f"/api/states/{raw}")["state"])), "entity"
    except Exception:
        return 1.0, "unavailable"


ENTITY_OPTION_KEYS = [
    "entity_load_power",
    "entity_critical_load_power",
    "entity_pv_power",
    "entity_pv_counter",
    "entity_battery_power",
    "entity_grid_power",
    "entity_outdoor_temperature",
    "entity_battery_soc",
    "entity_export_counter",
    "entity_grid_status",
    "entity_grid_voltage",
    "floor_input_entity",
    "entity_battery_soh",
]

SUPERVISOR_BASE = "http://supervisor"
_OPTIONS_LOCK = threading.Lock()


def supervisor_options() -> dict | None:
    """The options the Supervisor holds right now; None when it cannot say.

    The Supervisor writes /data/options.json only when the add-on starts
    ("changes to options take effect the next time the app starts"), so a
    value saved in the add-on settings or from the panel stayed invisible
    to the running add-on until a restart: the panel kept showing the old
    min SOC after a save. The Supervisor's stored options are the truth.
    """
    data = _self_info()
    stored = data.get("options") if data else None
    return dict(stored) if isinstance(stored, dict) else None


def _self_info() -> dict | None:
    """The Supervisor's /addons/self/info data; None when it cannot say."""
    try:
        request = urllib.request.Request(
            SUPERVISOR_BASE + "/addons/self/info",
            headers={"Authorization": f"Bearer {_token()}"},
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.load(response).get("data") or {}
    except Exception:
        return None


def addon_info() -> dict | None:
    """Which add-on the Supervisor runs this as, and its sidebar link state.

    Shown in the panel so the owner can see which installed copy the settings
    are saved to, and can switch the sidebar link from the panel itself.
    """
    data = _self_info()
    if not data:
        return None
    return {key: data.get(key) for key in ("slug", "name", "version", "ingress", "ingress_panel")}


def set_sidebar_link(enabled: bool) -> dict | None:
    """Show or hide the add-on's Home Assistant sidebar link (Supervisor ingress_panel)."""
    request = urllib.request.Request(
        SUPERVISOR_BASE + "/addons/self/options",
        data=json.dumps({"ingress_panel": bool(enabled)}).encode(),
        headers={"Authorization": f"Bearer {_token()}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            json.load(response)
    except urllib.error.HTTPError as error:
        try:
            message = json.load(error).get("message") or str(error)
        except Exception:
            message = str(error)
        raise RuntimeError(f"Supervisor: {message}") from None
    return addon_info()


def _write_options(opts: dict) -> None:
    tmp = DATA / "options.json.tmp"
    tmp.write_text(json.dumps(opts, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(DATA / "options.json")


def sync_options() -> dict:
    """Bring /data/options.json up to the Supervisor's stored options.

    Called before every run and whenever the panel reads the options, so an
    edit applies at the next run without restarting the add-on. Without the
    Supervisor (tests, a local run) the file stays as it is.
    """
    with _OPTIONS_LOCK:
        current = stored_options()
        stored = supervisor_options()
        if stored is None:
            return current
        # An empty settings object is a reset, not an unavailable Supervisor.
        if stored != current:
            _write_options(stored)
        return stored


def _post_options(opts: dict) -> None:
    request = urllib.request.Request(
        SUPERVISOR_BASE + "/addons/self/options",
        data=json.dumps({"options": opts}).encode(),
        headers={"Authorization": f"Bearer {_token()}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        json.load(response)


class OptionErrors(ValueError):
    """Every invalid edit of one save, keyed by option, so the panel can mark each field."""

    def __init__(self, errors: dict[str, str]):
        super().__init__("; ".join(errors.values()))
        self.errors = errors


def _check_changes(changes: dict, lang: str, stored: dict | None = None) -> tuple[dict, list[str], list[str], dict[str, str]]:
    """Coerce panel edits: (saved values, cleared keys, unknown keys, errors by key)."""
    filtered: dict = {}
    cleared: list[str] = []
    rejected: list[str] = []
    errors: dict[str, str] = {}
    changes, nested = _fold_inverter_edits(changes, stored)
    for key, value in changes.items():
        try:
            if key in discovery.AUTO_KEYS and not str(value if value is not None else "").strip():
                cleared.append(key)
            elif key in ENTITY_OPTION_KEYS:
                filtered[key] = options_meta.coerce_entity(key, value, lang)
            elif key in options_meta.OPTION_META and not options_meta.OPTION_META[key].get("entity"):
                filtered[key] = options_meta.coerce_option(key, value, lang)
            else:
                rejected.append(key)
        except ValueError as error:
            errors[key] = str(error)
    if nested and "extra_inverters" in errors:
        # The list as a whole was refused: mark the fields that were edited.
        message = errors.pop("extra_inverters")
        named = [k for k in nested if not k.startswith("!")]
        hit = [k for k in named if k.rsplit(".", 1)[-1] in message] or named
        errors.update(dict.fromkeys(hit, message))
    rejected += [k[1:] for k in nested if k.startswith("!")]
    return filtered, cleared, rejected, errors


_INVERTER_EDIT = re.compile(r"^extra_inverters\.(\d+)(?:\.(\w+))?$")
_INVERTER_FIELDS = (
    "name",
    "capacity_kwh",
    *settings_lists.INVERTER_ENTITY_KEYS,
    *settings_lists.INVERTER_TEMPLATE_KEYS,
)


def _fold_inverter_edits(changes: dict, stored: dict | None = None) -> tuple[dict, list[str]]:
    """Edits of the extra inverters made in the entities card, folded into the
    whole extra_inverters list (the one in this save when it is there, the
    stored one otherwise):

    - ``extra_inverters.<index>.<field>``: one field of that inverter; the
      index right after the last one adds an inverter;
    - ``extra_inverters.<index>`` with no value: that inverter is removed.

    The topology follows the list where it must (the first extra inverter
    makes a single site parallel, the last one removed makes it single), and
    arrays bound to a renamed or removed inverter follow it or fall back to
    the master. Returns the changes without those keys and the keys folded;
    one that names no inverter or no field comes back with a leading "!".
    """
    edits = {k: v for k, v in changes.items() if _INVERTER_EDIT.match(str(k))}
    if not edits:
        return changes, []
    rest = {k: v for k, v in changes.items() if k not in edits}
    if stored is None:
        stored = options()
    base = rest.get("extra_inverters")
    if not isinstance(base, list):
        base = stored.get("extra_inverters") or []
    rows = [dict(row) if isinstance(row, dict) else row for row in base]
    before = [str(r.get("name") or "") if isinstance(r, dict) else "" for r in rows]
    folded, removed = [], []
    for key, value in edits.items():
        index, field = _INVERTER_EDIT.match(key).groups()
        index = int(index)
        if field is None:
            if value in (None, "") and index < len(rows):
                removed.append(index)
                folded.append(key)
            else:
                folded.append("!" + key)
            continue
        if field not in _INVERTER_FIELDS:
            folded.append("!" + key)
            continue
        if index == len(rows):
            taken = {str(stored.get("inverter_name", settings_lists.MASTER_INVERTER_NAME)), *before}
            number = len(rows) + 2  # the master is inverter 1
            while f"Инвертор {number}" in taken:
                number += 1
            rows.append({"name": f"Инвертор {number}", **dict.fromkeys(_INVERTER_FIELDS[1:], "")})
            before.append("")
        if index >= len(rows) or not isinstance(rows[index], dict):
            folded.append("!" + key)
            continue
        rows[index][field] = "" if value is None else value
        folded.append(key)
    if not any(not k.startswith("!") for k in folded):
        return rest, folded
    renamed = {
        old: str(row.get("name") or "").strip()
        for old, row in zip(before, rows, strict=True)
        if old and isinstance(row, dict) and str(row.get("name") or "").strip() != old
    }
    gone = {before[i] for i in removed}
    rows = [row for i, row in enumerate(rows) if i not in removed]
    rest["extra_inverters"] = rows
    topology = rest.get("inverter_topology", stored.get("inverter_topology", "single"))
    if rows and topology == "single":
        rest["inverter_topology"] = "parallel"  # the add-on writes to the master only
    elif not rows and topology != "single":
        rest["inverter_topology"] = "single"
        if stored.get("battery_layout") == "separate":
            rest["battery_layout"] = "shared"
    arrays = rest.get("extra_pv_arrays")
    if not isinstance(arrays, list):
        arrays = stored.get("extra_pv_arrays") or []
    moved = [
        {**a, "inverter": "" if a.get("inverter") in gone else renamed.get(a.get("inverter"), a.get("inverter"))}
        if isinstance(a, dict) and a.get("inverter")
        else a
        for a in arrays
    ]
    if moved != arrays:
        rest["extra_pv_arrays"] = moved
    main = str(rest.get("panel_inverter", stored.get("panel_inverter") or "") or "")
    if main in gone or main in renamed:
        rest["panel_inverter"] = "" if main in gone else renamed[main]
    return rest, folded


def _validate_wiring(opts: dict, changes: dict, lang: str) -> None:
    try:
        settings_lists.check_topology(opts, lang)
    except ValueError as error:
        # The panel needs a key from the submitted form, before folding edits.
        if isinstance(error, settings_lists.WiringError) and error.key in changes:
            raise OptionErrors({error.key: str(error)}) from error
        keys = [k for k in changes if _INVERTER_EDIT.match(k)]
        related = ("entity_load_power", "entity_critical_load_power", "backup_layout", "ct_power_pairs", "battery_layout", "entity_battery_soc", "capacity_kwh", "extra_inverters",
                   "extra_pv_arrays", "panel_name", "panel_mppt", "panel_start", "pv_history", "panel_inverter", "inverter_topology",
                   "entity_pv_counter", "entity_export_counter", "entity_pv_power")
        keys.extend(k for k in related if k in changes)
        if not keys:
            raise
        raise OptionErrors({keys[0]: str(error)}) from error


def validate_options(changes: dict, lang: str = "ru") -> dict[str, str]:
    """Errors the panel shows next to each field while typing; nothing is saved."""
    filtered, cleared, _, errors = _check_changes(changes, lang)
    wiring = {"entity_load_power", "entity_critical_load_power", "backup_layout", "ct_power_pairs", "entity_pv_counter", "entity_export_counter", "entity_pv_power",
              "extra_pv_arrays", "panel_name", "panel_mppt", "panel_start", "pv_history", "panel_inverter", "extra_inverters", "inverter_topology", "battery_layout", "entity_battery_soc"}
    if not errors and (filtered.keys() | set(cleared)) & wiring:
        opts = {**options(), **filtered}
        for key in cleared:
            opts.pop(key, None)
        try:
            _validate_wiring(opts, changes, lang)
        except OptionErrors as error:
            return error.errors
    return errors


def update_options(changes: dict, lang: str = "ru") -> dict:
    """Write option edits from the panel through the Supervisor self-options API.

    Entity-binding keys are stored as stripped strings; every other editable
    option is validated and coerced against options_meta (type, range,
    choices), so a bad edit is rejected with a readable ValueError in the
    panel's language instead of failing the Supervisor schema check. Unknown keys are reported in
    "rejected" and dropped. The edits are merged into the options the
    Supervisor holds now — not into the local file, which lags until a
    restart and would silently undo edits made in the add-on settings —
    and the local file is updated at once, so the next run uses them.
    """
    nested = next((key for key in changes if _INVERTER_EDIT.match(key)), None)
    if not nested:
        filtered, cleared, rejected, errors = _check_changes(changes, lang)
        if errors:
            raise OptionErrors(errors)
        if not filtered and not cleared:
            return {"saved": {}, "rejected": rejected}
    # Fold indexed edits against the same snapshot that will be written.
    with _OPTIONS_LOCK:
        stored = supervisor_options()
        if stored is None:
            stored = stored_options()
        if nested:
            local = options()
            if [r.get("name") for r in local.get("extra_inverters") or []] != [
                r.get("name") for r in stored.get("extra_inverters") or []
            ]:
                message = ("Inverter list changed. Reload settings before saving." if lang == "en"
                           else "Список инверторов изменился, обновите настройки перед сохранением.")
                raise OptionErrors({nested: message})
            filtered, cleared, rejected, errors = _check_changes(changes, lang, stored)
            if errors:
                raise OptionErrors(errors)
            if not filtered and not cleared:
                return {"saved": {}, "rejected": rejected}
        opts = {**stored, **filtered}
        for key in cleared:
            opts.pop(key, None)
        _validate_wiring(opts, changes, lang)
        _post_options(opts)
        _write_options(opts)
    secrets = {k for k, m in options_meta.OPTION_META.items() if m["type"] == "secret"}
    saved = {k: ("***" if k in secrets and v else v) for k, v in filtered.items()}
    # The panel clears the mark of an edited field by its own key.
    saved.update({k: v for k, v in changes.items() if _INVERTER_EDIT.match(str(k)) and k not in rejected})
    return {"saved": saved, "cleared": cleared, "rejected": rejected}


def apply_discovery(candidate: dict, lang: str = "ru") -> dict:
    """Explicitly save a reviewed device, clearing incompatible old bindings."""
    return apply_discovery_set([candidate], "", "single", lang)


def apply_discovery_set(
    candidates: list[dict], master_id: str | None, topology: str, lang: str = "ru"
) -> dict:
    """Save several reviewed inverters on one battery (master + extra_inverters)."""
    stored = options().get("extra_inverters") or []
    return update_options(
        discovery.set_options(candidates, master_id, topology, stored, lang), lang=lang
    )


_TOPOLOGY_LABELS = {
    "single": ("Один инвертор", "Single inverter"),
    "parallel": ("Параллельно", "Parallel"),
    "independent": ("Независимо", "Independent"),
}


def discovery_preview(
    candidates: list[dict], master_id: str | None, topology: str, lang: str = "ru"
) -> dict:
    """What saving this discovery choice would store, and what it would drop.

    Saving replaces the whole inverter set, so an owner with extra inverters
    who saves one found inverter loses them; the warnings say so first.
    Nothing is saved here.
    """
    current = options()
    stored = current.get("extra_inverters") or []
    proposed = discovery.set_options(candidates, master_id, topology, stored, lang)
    ru = lang != "en"
    warnings = []
    old = str(current.get("inverter_topology") or "single")
    new = proposed["inverter_topology"]
    if old != new:
        label = {k: v[0 if ru else 1] for k, v in _TOPOLOGY_LABELS.items()}
        warnings.append(
            f"Схема сменится: «{label.get(old, old)}» → «{label.get(new, new)}»"
            if ru
            else f"The topology changes: «{label.get(old, old)}» → «{label.get(new, new)}»"
        )
    pairs = proposed.get("ct_power_pairs")
    if len(candidates) > 1 and any(c["found"].get("ct_power_pairs") for c in candidates):
        warnings.append(
            "Выбрано несколько инверторов. Общие CT нужно указать вручную после сохранения."
            if ru else "Multiple inverters selected. Configure site-wide CTs manually after saving."
        )
    if any(c.get("ct_incomplete") for c in candidates):
        warnings.append(
            "Не удалось сопоставить CT всех фаз. Проверьте датчики активной мощности в ваттах."
            if ru else "Could not pair CTs on every phase. Check the active power sensors in watts."
        )
    if current.get("ct_power_pairs") and not pairs:
        warnings.append("Прежние пары CT будут удалены." if ru else "Existing CT pairs will be cleared.")
    if pairs and proposed["entity_load_power"] == proposed["entity_critical_load_power"]:
        warnings.append(
            "Нет отдельного датчика UPS. Для расчёта по CT проверьте, что общая нагрузка включает ветку вне UPS."
            if ru else "No dedicated UPS sensor. Check that the load includes non-backup appliances before using CTs."
        )
    removed = discovery.removed_extras(candidates, master_id, stored, lang)
    if removed:
        warnings.append(
            f"Будут удалены дополнительные инверторы: {', '.join(removed)} — история нагрузки и PV пересоберётся для нового набора"
            if ru
            else f"Saving removes the extra inverters: {', '.join(removed)} — load and PV history is rebuilt for the new set"
        )
    if new == "independent" and discovery.flags_not_everywhere(candidates):
        warnings.append(
            "Флаг заряда из сети найден не у всех инверторов — управление флагами выключено"
            if ru
            else "The grid-charge flag was not found on every inverter — flag control is turned off"
        )
    return {"options": proposed, "warnings": warnings}


ENTITY_CHECK_LABELS = {
    "load_kw": "Мощность нагрузки",
    "critical_load_kw": "Критическая нагрузка",
    "pv_measured_kw": "Мощность солнца",
    "battery_power_kw_raw_sign": "Мощность батареи",
    "grid_power_kw_raw_sign": "Мощность сети",
    "temp_air_observed_c": "Уличная температура",
}
ENTITY_CHECK_LABELS_EN = {
    "load_kw": "Load power",
    "critical_load_kw": "Critical load",
    "pv_measured_kw": "PV power",
    "battery_power_kw_raw_sign": "Battery power",
    "grid_power_kw_raw_sign": "Grid power",
    "temp_air_observed_c": "Outdoor temperature",
}


def validate_entities() -> list[dict]:
    """Live-check every configured entity against the HA state machine.

    Returns one row per parameter: label, entity id, current state and a
    status — ok / ok_number (manual number) / skipped (empty optional) /
    missing (404) / not_numeric / unexpected. Never raises.
    """
    opts = options()
    # Keep the sensor editor accessible even if Supervisor settings lack a bank.
    ent = resolve_entities({**opts, "battery_layout": "shared"})
    # One bounded read: dozens of missing entities must not each wait ten
    # seconds, especially on an unconfigured or multi-inverter installation.
    states = _STATES if _STATES is not None and time.monotonic() - _STATES_AT < STATES_MAX_AGE_S else None
    if states is None:
        try:
            rows = ha_get("/api/states", timeout=10)
            states = {s["entity_id"]: s for s in rows if isinstance(s, dict) and s.get("entity_id")}
        except Exception:
            states = {}
    # (label ru, label en, entity value, kind, option key or None when not directly editable)
    specs: list[tuple[str, str, str, str, str | None]] = [
        (
            ENTITY_CHECK_LABELS[field],
            ENTITY_CHECK_LABELS_EN[field],
            str(entity or ""),
            "number",
            MEAN_SENSOR_FIELDS[field][0],
        )
        for field, (entity, _scale) in ent["mean_sensors"].items()
    ]
    specs += [
        ("SOC батареи", "Battery SOC", str(ent["soc"] or ""), "number", "entity_battery_soc"),
        ("Счётчик выработки панелей", "PV production meter", str(opts.get("entity_pv_counter") or ""), "number", "entity_pv_counter"),
        ("Счётчик экспорта", "Export counter", str(ent["export_counter"] or ""), "number", "entity_export_counter"),
        ("Статус сети", "Grid status", str(ent["grid_binary"] or ""), "binary", "entity_grid_status"),
    ]
    specs += [
        ("Напряжение сети", "Grid voltage", str(opts.get("entity_grid_voltage") or ""), "number", "entity_grid_voltage")
    ]
    # Zone rows are not edited one by one; their source is the template's.
    zone_source: dict[str, str] = {}
    for n in range(len(ent["tou_soc"])):
        specs.append((f"Зона {n + 1}: SOC", f"Zone {n + 1}: SOC", str(ent["tou_soc"][n] or ""), "number", None))
        zone_source[specs[-1][0]] = "tou_soc_entity_template"
        specs.append((f"Зона {n + 1}: время старта", f"Zone {n + 1}: start time", str(ent["tou_time"][n] or ""), "time", None))
        zone_source[specs[-1][0]] = "tou_time_entity_template"
    for n, entity in enumerate(ent.get("tou_grid_charge", []), start=1):
        kind = "select" if entity.startswith("select.") else "binary"
        specs.append((f"Зона {n}: заряд из сети", f"Zone {n}: grid charge", entity, kind, None))
        zone_source[specs[-1][0]] = "tou_grid_charge_entity_template"
    specs.append(("Порог SOC (helper)", "SOC floor (helper)", str(ent["floor_input"] or ""), "number", "floor_input_entity"))
    specs.append(("SoH батареи", "Battery SoH", str(opts.get("entity_battery_soh") or ""), "soh", "entity_battery_soh"))

    # Several inverters: each one's sensors and zones form their own group
    # ("Inverter 1", "Inverter 2" in the panel language), and an extra inverter's sensors are edited
    # in place (key extra_inverters.<index>.<option>), empty ones included.
    multi = len(ent["inverters"]) > 1
    inverter_of: dict[int, int] = {}  # spec index -> inverter index
    # Which arrays hang on which inverter: array 1 on the master, an extra
    # array on the inverter it names (the master when it names none).
    names = [i["name"] for i in ent["inverters"]]
    arrays_of: dict[int, list[str]] = {}
    for position, array in enumerate(pv_arrays_report(opts, datetime.now(UTC))):
        owner = str(
            (opts.get("extra_pv_arrays") or [{}])[position - 1].get("inverter")
            if position
            else opts.get("panel_inverter")
        ) or ""
        arrays_of.setdefault(names.index(owner) if owner in names else 0, []).append(
            f"{array['name']}: {_ru(array['kwp'])} кВтп, {array['tilt_deg']:.0f}°/{array['azimuth_deg']:.0f}°"
        )

    def arrays_row(index: int, name: str) -> tuple:
        return (f"{name}: Панели", f"{name}: Panels", "; ".join(arrays_of.get(index, [])), "info", None)

    if multi:
        # The master's arrays right after its sensors, before its zones.
        zones_at = next((at for at, spec in enumerate(specs) if zone_source.get(spec[0])), len(specs))
        specs.insert(zones_at, arrays_row(0, names[0]))
        for at, spec in enumerate(specs):
            if spec[4] in settings_lists.INVERTER_ENTITY_KEYS or zone_source.get(spec[0]) or spec[3] == "info":
                inverter_of[at] = 0
    extra_labels = [
        *((ENTITY_CHECK_LABELS[f], ENTITY_CHECK_LABELS_EN[f], MEAN_SENSOR_FIELDS[f][0]) for f in SUMMED_FIELDS),
        ("SOC батареи", "Battery SOC", "entity_battery_soc"),
        ("Счётчик выработки панелей", "PV production meter", "entity_pv_counter"),
        ("Счётчик экспорта", "Export counter", "entity_export_counter"),
    ]
    template_labels = [
        ("Шаблон SOC зон", "Zone SOC template", "tou_soc_entity_template"),
        ("Шаблон времени зон", "Zone time template", "tou_time_entity_template"),
        ("Шаблон флага заряда из сети", "Grid-charge flag template", "tou_grid_charge_entity_template"),
    ]
    for index, (inverter, extra) in enumerate(
        zip(ent["inverters"][1:], opts.get("extra_inverters") or []), start=1
    ):
        name = inverter["name"]
        first = len(specs)
        specs.append((f"{name}: Название", f"{name}: Name", name, "text", f"extra_inverters.{index - 1}.name"))
        for label, label_en, option in extra_labels:
            entity = str(extra.get(option) or "")
            specs.append((f"{name}: {label}", f"{name}: {label_en}", entity, "number", f"extra_inverters.{index - 1}.{option}"))
        specs.append(arrays_row(index, name))
        for label, label_en, option in template_labels:
            text = str(extra.get(option) or "")
            specs.append((f"{name}: {label}", f"{name}: {label_en}", text, "text", f"extra_inverters.{index - 1}.{option}"))
        for n in range(len(inverter["tou_soc"])):
            specs.append((f"{name}: Зона {n + 1}: SOC", f"{name}: Zone {n + 1}: SOC", inverter["tou_soc"][n], "number", None))
            specs.append((f"{name}: Зона {n + 1}: время старта", f"{name}: Zone {n + 1}: start time", inverter["tou_time"][n], "time", None))
        for n, entity in enumerate(inverter["tou_grid_charge"], start=1):
            kind = "select" if entity.startswith("select.") else "binary"
            specs.append((f"{name}: Зона {n}: заряд из сети", f"{name}: Zone {n}: grid charge", entity, kind, None))
        inverter_of.update(dict.fromkeys(range(first, len(specs)), index))

    try:
        sources = option_sources()
    except Exception:
        sources = {}
    results = []
    for at, (label, label_en, entity, kind, key) in enumerate(specs):
        entity = entity.strip()
        option = (key or "").rsplit(".", 1)[-1]  # the option an extra inverter's row stands for
        row = {
            "label": label,
            "label_en": label_en,
            "entity": entity,
            "state": None,
            "status": "ok",
            "key": key,
            "hint": options_meta.entity_hint(option) if key else None,
            "hint_en": options_meta.entity_hint(option, "en") if key else None,
            **({"plain": True} if kind in ("text", "info") else {}),
            "source": sources.get(key or zone_source.get(label, "")),
            **options_meta.entity_group(key or zone_source.get(label, "")),
        }
        if at in inverter_of:
            name = ent["inverters"][inverter_of[at]]["name"]
            prefix = f"{name}: "
            row.update(
                group=name,
                group_en=name,
                # Before every site-wide group, in the order of the inverters.
                group_order=inverter_of[at] - len(ent["inverters"]),
                short=label.removeprefix(prefix),
                short_en=label_en.removeprefix(prefix),
                inverter_index=inverter_of[at],
            )
        if kind in ("text", "info"):
            # A name, a template or a note: nothing to read from Home Assistant.
            if kind == "text" and option in options_meta.OPTION_META:
                meta = options_meta.OPTION_META[option]
                row.update(hint=meta.get("hint"), hint_en=meta.get("hint_en") or meta.get("hint"))
            row["status"] = "ok" if entity else "skipped"
            row["state"] = "" if entity else None
            results.append(row)
            continue
        if not entity:
            row["status"] = "missing" if key in discovery.REQUIRED_KEYS else "skipped"
            results.append(row)
            continue
        if kind in ("number", "soh") and _plain_number(entity) is not None:
            # Manual constant, not an entity id (e.g. outdoor temperature "20").
            row.update(state=entity, status="ok_number")
            results.append(row)
            continue
        try:
            state = str(states[entity]["state"])
        except Exception:
            row["status"] = "missing"
            results.append(row)
            continue
        row["state"] = state
        if kind in ("number", "soh"):
            try:
                float(state)
            except ValueError:
                row["status"] = "not_numeric"
        elif kind == "binary" and state not in ("on", "off"):
            row["status"] = "unexpected"
        elif kind == "select" and state in ("unknown", "unavailable"):
            row["status"] = "unexpected"
        elif kind == "time" and ":" not in state:
            row["status"] = "unexpected"
        results.append(row)
    return results


def _entity_issue_note(checks: list[dict]) -> str | None:
    """One notification line listing broken entity bindings, if any."""
    problems = [c for c in checks if c["status"] in ("missing", "not_numeric", "unexpected")]
    if not problems:
        return None
    wording = {"missing": "не найдена", "not_numeric": "не число", "unexpected": "странное значение"}
    items = "; ".join(
        f"{c['label']} ({c['entity']}): {wording[c['status']]}" for c in problems
    )
    return f"• ⚠️ Проверь настройки сущностей: {items}"


def recommend_zone_socs(
    programs: list[dict],
    floors: list[float],
    reserve_floors: list[float],
    starts: pd.DatetimeIndex,
    tz: ZoneInfo,
    step_pct: int = 5,
) -> None:
    """Heuristic Batt% per TOU zone, stored as program["recommended_soc_pct"].

    Each zone gets the floating floor of its own start hour (next occurrence
    in the horizon; the current hour for the zone in effect right now),
    raised to the highest outage reserve inside the zone's window. The start-hour floor alone is the daily low for a zone such as
    09:00-17:00; the inverter holds that one value all afternoon, so on a
    cloudy day the battery could drain below the reserve the evening hours
    of the same zone need.
    """
    windows = optimize.zone_windows(programs, starts, tz)
    for program in programs:
        zone = windows[program["n"]]
        if zone is None:
            program["recommended_soc_pct"] = None
            continue
        start = 0 if zone.current else zone.match
        program["recommended_soc_pct"] = max(
            round(floors[start] * 100),
            optimize.reserve_floor_pct(reserve_floors, zone.window, step_pct),
        )


def autotune_overrides() -> dict:
    """{option: value the next run uses} where autotune replaces a saved setting."""
    try:
        configured = options()
        effective, _, _ = hardware.effective_options(configured, hardware.load(DATA))
    except Exception:
        return {}
    return {
        key: value
        for key, value in effective.items()
        if not key.startswith("_") and key in configured and value != configured[key]
    }


STAND_IN_STATE = "stand_in_since.json"
STAND_IN_MAX_HOURS = 24


def _stand_in_holds(stand_in: bool, now: datetime) -> bool:
    """Whether the "raise only" rule of a stand-in plan is still in force:
    for STAND_IN_MAX_HOURS from the first run without an optimizer plan."""
    path = DATA / STAND_IN_STATE
    if not stand_in:
        data_store.remove(path)
        return False
    try:
        since = datetime.fromisoformat(data_store.read_json(path)["since_utc"])
    except (OSError, ValueError, KeyError, TypeError):
        since = now
        try:
            data_store.write_json(path, {"since_utc": now.isoformat()})
        except OSError:
            pass
    return now - since < timedelta(hours=STAND_IN_MAX_HOURS)


def _apply_mode_still_on() -> bool:
    """apply_mode as saved right now (the run's copy is read at its start).

    The Supervisor's stored options are read again first: an off switch in
    the add-on's Configuration tab reaches the local file only through
    sync_options.
    """
    try:
        sync_options()
    except Exception:
        pass  # Supervisor unreachable: the local file is the latest we know
    try:
        return bool(options().get("apply_mode", False))
    except Exception:
        return False  # cannot confirm the owner still wants writes


@dataclasses.dataclass(frozen=True)
class Forecast:
    """Load and PV forecasts of one run, and how they were made."""

    weather: pd.DataFrame | None
    weather_name: str | None
    weather_stale: bool
    model: str
    models_learning: bool
    snow_state: dict | None
    snow_error: str | None
    snow_left: np.ndarray
    snow_closed: np.ndarray
    snow_applied: bool
    snow_loss_pct: int
    load_prediction: pd.DataFrame
    load_method: str
    load_fallback_reason: str | None
    pv_p10: list[float]
    pv_p50: list[float]
    pv_p90: list[float]
    pv_method: str
    pv_fallback_reason: str | None
    raw_load: tuple
    raw_pv: tuple
    model_versions: dict
    calibrations: dict
    drift: dict
    self_learning_error: str | None
    pv_stages: dict
    pv_checks: dict
    pv_solcast: dict | None
    solcast_block: dict | None
    pv_ensemble: dict | None
    pv_spread: np.ndarray
    pv_nowcast: dict | None
    pv_p50_before_snow: list[float]
    comparison: dict | None
    candidates: dict
    pv_p50_before_nowcast: list[float]
    pv_day: dict | None
    pv_day2: dict | None


@dataclasses.dataclass(frozen=True)
class OutageReserve:
    """The outage reserve and the SOC floors of one run."""

    soh: float
    soh_source: str
    memory: float
    settings: ReserveSettings
    grid_down: bool
    events: list[OutageEvent]
    off_grid: OutageEvent | None
    plan: ReservePlan
    regime: dict
    tuning: dict | None
    margin_hours: float
    margin_kwh: float
    risk: OutageRiskProfile | None
    stats: dict
    risk_windows: list[str]
    reserve_by_hour: list[float]
    profile: FloorProfile
    reserve_shortfall_kwh: float
    floors_plan: list[float]
    floors: list[float]
    recommended_floor: float
    reserve_floors_plan: list[float]


@dataclasses.dataclass(frozen=True)
class InverterView:
    """The inverter as one run read it."""

    floor_warning: str | None
    current_floor: float
    battery_now: float
    programs: list[dict]
    inverter_notes: list[str]
    master_notes: list[str]
    programs_by_inverter: dict[int, list[dict]] | None
    would_raise: list[dict]


@dataclasses.dataclass(frozen=True)
class BmsCalibration:
    """The BMS calibration charge of one run (calib: its status)."""

    calib: dict
    calib_zones: set[int]
    full_soc: float
    floors_plan: list[float]


@dataclasses.dataclass(frozen=True)
class Writes:
    """What one run wrote to the inverter (confirmed) and what failed or waits."""

    applied: list[str]
    applied_zones: list[tuple[int, int]]
    applied_flags: list[tuple[int, str]]
    apply_errors: list[str]
    deferred: int
    held_commands: list[dict]


@dataclasses.dataclass(frozen=True)
class RunFacts:
    """Everything one run decided: what the texts and the report are made of."""

    configured: dict
    learned_hardware: dict | None
    opts: dict
    autotune_notes: list[str]
    autotune_notes_en: list[str]
    ent: dict
    entity_checks: list[dict]
    site: dict
    tz: ZoneInfo
    audit: pd.DataFrame
    appended: int
    new_transitions: int
    issue: datetime
    starts: pd.DatetimeIndex
    starts_plan: pd.DatetimeIndex
    caps: adapter.InverterCaps
    optimizer_plan: dict | None
    optimizer_error: str | None
    flexible: list[dict]
    autonomy_hours: float | None
    outage_now: dict | None
    grid_charge: list[dict]
    scheduled: bool
    inverter_set_refresh: dict | None
    hold_until: str | None
    load_day: dict
    load_day2: dict
    delta_pp: int
    entity_note: str | None
    apply_mode: bool
    forecast: Forecast
    reserve: OutageReserve
    inverter: InverterView
    bms: BmsCalibration
    writes: Writes


def pv_scope(site, opts, inverter_set, method):
    geometry = sorted((a["kwp"], a["tilt_deg"], a["azimuth_deg"]) for a in pv_arrays_report(opts))
    config = [site["latitude"], site["longitude"], weather_models.selected(site), geometry,
              inverter_set, opts.get("entity_pv_power"), opts.get("solcast_rooftop_id"), method]
    if method == "fallback":
        config.append("cloud-irradiance-v1")
    if signature := pv_periods.signature(opts):
        config.append(signature)
    return hashlib.sha256(json.dumps(config).encode()).hexdigest()[:20]


def _ecmwf_curve(directory, inputs, opts, inverter_set):
    from retrain import geometry_changed

    if inputs is None or not (directory / "bundle.json").exists():
        return None
    if bundle_inverter_set(directory) != inverter_set:
        return None
    bundle = data_store.load_model(PvQuantileBundle.load, directory)
    if geometry_changed(bundle.geometry, opts) or not pv_periods.compatible(directory, opts):
        return None
    refresh_tilts(bundle, opts)
    power = bundle.predict(inputs).pv_p50_kw.where(inputs.poa_forecast_kw.notna())
    return [round(float(v), 4) if np.isfinite(v) and v >= 0 else None for v in power]


def _saved_comparison(model, site):
    """The last downloaded comparison weather for this place, of any hour, or None."""
    try:
        saved = data_store.read_json(DATA / f"comparison_{model}.json")
        if saved["key"][1:] != [site["latitude"], site["longitude"]]:
            return None
        return _weather_frame(saved["payload"])
    except (OSError, ValueError, KeyError):
        return None


def _simple_curve(auto, frame, directory, geometry, site, opts, inverter_set, starts):
    """Plain mean of the Auto and ECMWF models. Logged for comparison, never planned on.

    Without a fresh ECMWF frame the saved one serves. An hour with no ECMWF
    value stays empty: Auto alone is not the average.
    """
    if frame is None:
        weather = _saved_comparison("ecmwf", site)
        if weather is None:
            return None
        frame = pv_weather_frame(geometry, weather, starts)
    ecmwf = _ecmwf_curve(directory, frame, opts, inverter_set)
    if ecmwf is None:
        return None
    return [None if b is None else round((a + b) / 2, 4) for a, b in zip(auto, ecmwf, strict=True)]


def _weather_trace(weather, starts):
    """Hourly inputs in plan order. Radiation and snowfall are end-stamped."""
    if weather is None:
        return {}
    result = {}
    after = starts + pd.Timedelta(hours=1)
    for name in ("shortwave_radiation", "cloud_cover", "temperature_2m", "snowfall",
                 "snow_depth", *pv_lab.WEATHER_FEATURES):
        if name not in weather:
            continue
        column = pd.to_numeric(weather[name], errors="coerce")
        values = column.reindex(after).to_numpy()
        if name.startswith("cloud") or name == "temperature_2m":
            values = pd.DataFrame([column.reindex(starts).to_numpy(), values]).mean().to_numpy()
        result[name] = [round(float(v), 4) if np.isfinite(v) else None for v in values]
    return result


def _compare_weather(site, opts, starts, bundle, auto, log, audit, issue, tz, frames):
    """Pass all fresh weather inputs through the same site PV predictor."""
    alternatives = [m for m in weather_models.MODEL_IDS if m != "auto"]
    with ThreadPoolExecutor(max_workers=3) as pool:
        requests = {
            m: pool.submit(archive_weather, dict(site, open_meteo_model=m, comparison=True))
            for m in alternatives
        }
    bands = {"auto": np.asarray(auto, dtype=float)}
    for model, request in requests.items():
        weather, _, stale = request.result()
        if stale:
            raise ValueError(f"{model}: stale")
        frames.setdefault("trace", {})[model] = _weather_trace(weather, starts)
        if bundle is None:
            if "cloud_cover" not in weather:
                raise ValueError(f"{model}: no cloud cover")
            band = np.asarray(_fallback_pv_forecast(starts, opts, weather))
        else:
            frame = pv_weather_frame(bundle.geometry, weather, starts)
            if model == "ecmwf":
                frames[model] = frame
            if frame["poa_forecast_kw"].isna().any():
                raise ValueError(f"{model}: incomplete radiation")
            prediction = bundle.predict(frame)
            band = prediction[["pv_p10_kw", "pv_p50_kw", "pv_p90_kw"]].to_numpy(dtype=float).T
        bands[model] = band
    if any(b.shape != (3, len(starts)) or not np.isfinite(b).all() for b in bands.values()):
        raise ValueError("invalid weather prediction")
    sites = [site["latitude"], site["longitude"], bool(bundle is not None), pv_arrays_report(opts)]
    comparison = review.weather_weights(log, audit, issue, tz)  # already scoped by physical configuration
    candidates = {"weather_site": sites, "weather_p50": {m: b[1].round(4).tolist() for m, b in bands.items()}}
    mixed = sum(bands[m] * w for m, w in comparison["weights"].items())
    return comparison, candidates, mixed.tolist()


@solar_cache()
def _forecast(
    opts: dict, ent: dict, site: dict, tz, audit: pd.DataFrame, issue: datetime, starts_plan
) -> tuple[pd.DataFrame, Forecast]:
    """Load and PV forecasts for the plan horizon, after every learned
    correction (snow, self-correction, Solcast, ensemble, nowcast). Returns
    the audit with snow-covered hours marked, and the forecast."""
    models_learning = False
    model = weather_models.selected(site)
    models_dir = weather_models.scoped(DATA / "models", model)
    # Weather comes first: its temperature backstops the load-model features
    # on sites without an outdoor sensor, then feeds the PV forecast itself.
    # Observed sensor values win where present; Open-Meteo only fills gaps.
    try:
        weather, weather_name, weather_stale = archive_weather(site)
    except OSError:
        weather, weather_name, weather_stale = None, None, True
    # Snow on the panels (see snow.py): the state follows the weather and the
    # measured PV, and covered hours leave the PV targets before anything
    # below learns from them. Never let it break the plan.
    log = learning.forecast_snapshot(DATA / "forecast_log.jsonl")
    snow_state, snow_error = None, None
    try:
        # A full battery or a saturated charger can imitate snow on the panels.
        snow_audit = audit.copy()
        snow_audit.loc[pv_sink_limited_mask(audit, opts.get("max_charge_kw")), "possible_pv_curtailment"] = True
        snow_state = snow.update(
            snow.load_state(DATA / snow.STATE_FILE),
            weather,
            snow_audit,
            log,
            issue,
            [(a.tilt_at if a.tilt_schedule else a.tilt_deg, a.kwp) for a in _pv_planes({**opts, **site})],
        )
        snow.save_state(DATA / snow.STATE_FILE, snow_state)
        audit, marked = snow.mark_audit(audit, snow_state, issue)
        if marked:
            _write_audit(snow.mark_audit(_read_audit(), snow_state, issue)[0])
    except Exception as exc:
        snow_state, snow_error = None, _failure(exc)
    audit.attrs["backup_layout"] = opts.get("backup_layout", "auto")
    load_method = "model"
    load_fallback_reason = None
    # A model of another inverter set learned part of today's sums (after an
    # inverter is added, about half the load): the fallback is safer.
    inverter_set = inverter_set_fingerprint(ent)
    try:
        load_bundle = data_store.load_model(LoadQuantileBundle.load, models_dir / "load_quantiles_v1")
        if bundle_inverter_set(models_dir / "load_quantiles_v1") != inverter_set:
            raise ValueError(OTHER_SET_REASON)
        if bundle_load_basis(models_dir / "load_quantiles_v1") != load_basis(opts):
            raise ValueError("Изменился состав прогнозируемой нагрузки")
        load_prediction = forecast_load(load_bundle, audit, starts_plan, issue, weather)
    except (OSError, ValueError, KeyError) as exc:
        models_learning = True
        load_method = "fallback"
        load_fallback_reason = f"{type(exc).__name__}: {exc}"[:300]
        load_prediction = _fallback_load_prediction(audit, starts_plan, tz)

    pv_bundle = None
    pv_fallback_reason = None
    try:
        pv_bundle = data_store.load_model(PvQuantileBundle.load, models_dir / PV_MODEL)
    except (OSError, ValueError):
        models_learning = True
    if pv_bundle is not None and bundle_inverter_set(models_dir / PV_MODEL) != inverter_set:
        pv_bundle = None
        models_learning = True
        pv_fallback_reason = OTHER_SET_REASON
    if pv_bundle is not None:
        # A failed or deferred retrain leaves the previous bundle on disk.
        # Use the same tolerances as retraining, even on manual replans.
        from retrain import geometry_changed

        if geometry_changed(pv_bundle.geometry, opts) or not pv_periods.compatible(models_dir / PV_MODEL, opts):
            pv_bundle = None
            models_learning = True
            pv_fallback_reason = "модель обучена на другой конфигурации панелей"
    if weather is None:
        # No internet and no archived vintage at all: assume zero solar, the
        # conservative direction for battery planning, and say so in the report.
        weather_stale = True
        pv_p10 = [0.0] * PLAN_HOURS
        pv_p50 = [0.0] * PLAN_HOURS
        pv_p90 = [0.0] * PLAN_HOURS
    elif pv_bundle is not None:
        refresh_tilts(pv_bundle, opts)
        inputs = pv_weather_frame(pv_bundle.geometry, weather, starts_plan)
        pv_prediction = pv_bundle.predict(inputs)
        pv_p10 = [float(pv_prediction["pv_p10_kw"].iloc[i]) for i in range(PLAN_HOURS)]
        pv_p50 = [float(pv_prediction["pv_p50_kw"].iloc[i]) for i in range(PLAN_HOURS)]
        pv_p90 = [float(pv_prediction["pv_p90_kw"].iloc[i]) for i in range(PLAN_HOURS)]
    else:
        pv_p10, pv_p50, pv_p90 = _fallback_pv_forecast(starts_plan, opts, weather)
    pv_method = "model" if weather is not None and pv_bundle is not None else "fallback"
    model_versions = {
        "load": learning.bundle_version(models_dir / "load_quantiles_v1")
        if load_method == "model"
        else None,
        "pv": learning.bundle_version(models_dir / PV_MODEL)
        if pv_method == "model"
        else None,
    }
    for target, version in model_versions.items():
        if version is None:
            # None means "any version" to calibration. Without a live
            # bundle no previous model's errors should teach this forecast.
            model_versions[target] = f"{model}:unavailable"
        elif model != "auto":
            model_versions[target] = f"{model}:{version}"

    # Self-correction between retrains: the RAW forecasts are logged (below,
    # once the reserve is known) and the last two weeks of issued-vs-actual
    # pairs shift load P50 per hour and rescale its P10/P90 band. Never let
    # it break the daily plan.
    raw_load = tuple(
        load_prediction[f"load_{q}_kw"].to_numpy(dtype=float).tolist() for q in ("p10", "p50", "p90")
    )
    scope = pv_scope(site, opts, inverter_set, pv_method)
    pv_log = [e for e in log if e.get("pv_scope") == scope]
    changed_site = bool(log and log[-1].get("pv_scope") != scope)
    trace = {
        "scope": scope, "inverter_set": inverter_set, "time_zone": opts.get("time_zone"),
        "inverters": len(ent.get("inverters", [])), "max_charge_kw": opts.get("max_charge_kw"),
        "periods": pv_periods.signature(opts), "mppt_scope": mppt.scope(opts, inverter_set),
        "trained_until": str(pv_bundle.trained_until) if getattr(pv_bundle, "trained_until", None) else None,
        "arrays": [{k: a[k] for k in ("kwp", "tilt_deg", "tilt_schedule", "azimuth_deg", "start", "until") if k in a}
                   for a in pv_periods.versions(opts)],
        "sensor": hashlib.sha256(str(opts.get("entity_pv_power")).encode()).hexdigest()[:12],
        "method": pv_method, "version": model_versions["pv"], "bundle": PV_MODEL,
        "fallback": pv_fallback_reason, "provider": model, "weather_name": weather_name,
        "stale": weather_stale, "weather": _weather_trace(weather, starts_plan),
        "provider_p50": np.round(pv_p50, 4).tolist(),
    }
    comparison, candidates = None, {}
    frames = {}
    if model == "auto":
        comparison = {"status": "unavailable", "weights": {"auto": 1}}
        if weather is not None and not weather_stale:
            try:
                comparison, candidates, mixed = _compare_weather(
                    site, opts, starts_plan, pv_bundle, (pv_p10, pv_p50, pv_p90), pv_log, audit, issue, tz, frames
                )
                pv_p10, pv_p50, pv_p90 = mixed
            except Exception as exc:
                print(f"Weather comparison skipped: {exc}", flush=True)
    raw_pv = (list(pv_p10), list(pv_p50), list(pv_p90))
    calibrations: dict = {}
    drift: dict = {}
    self_learning_error = None
    # Every PV correction below is logged as what it made of the band it
    # received (pv_stages) and judged on live data against that band: one
    # that steadily worsened the last two weeks is switched off, and comes
    # back once its logged shadow would not have been worse (learning.py).
    pv_stages: dict = {}
    pv_checks: dict = {}
    checks_path = weather_models.scoped(DATA / "pv_stage_checks.json", model)
    try:
        try:
            previous_checks = json.loads(checks_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous_checks = {}
        pv_checks = learning.stage_checks(
            pv_log, audit, issue, {} if changed_site else previous_checks
        )
        checks_path.parent.mkdir(parents=True, exist_ok=True)
        checks_path.write_text(json.dumps(pv_checks, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:
        pv_checks = {}
        self_learning_error = _failure(exc)

    def stage_on(name: str) -> bool:
        return bool((pv_checks.get(name) or {}).get("on", True))

    def pv_stage(name: str, on: bool, after) -> None:
        nonlocal pv_p10, pv_p50, pv_p90
        band = learning.record_stage(pv_stages, name, on, (pv_p10, pv_p50, pv_p90), after)
        pv_p10, pv_p50, pv_p90 = (v.tolist() for v in band)

    try:
        calibrations, drift = learning.self_correct(
            log,
            audit,
            tz,
            issue,
            versions=model_versions,
        )
        drift_path = weather_models.scoped(DATA / "drift_state.json", model)
        drift_path.parent.mkdir(parents=True, exist_ok=True)
        drift_path.write_text(json.dumps(drift, ensure_ascii=False), encoding="utf-8")
        if load_method == "model":
            c10, c50, c90 = calibrations["load"].apply(*raw_load, starts_plan, tz)
            load_prediction = pd.DataFrame(
                {"load_p10_kw": c10, "load_p50_kw": c50, "load_p90_kw": c90}, index=starts_plan
            )
    except Exception as exc:
        calibrations, drift = {}, {}
        self_learning_error = self_learning_error or _failure(exc)

    # Solcast (optional): logged every run; blended into the band only once
    # the measured hours show that the blend beats our forecast alone
    # (solcast_blend.py). No key, no download or no proof: the band is ours.
    solcast_block: dict | None = None
    pv_solcast: dict | None = None
    try:
        solcast_block = solcast_shadow(opts, starts_plan, issue)
    except Exception:
        solcast_block = None
    # Without weather the band is a deliberate "no sun": Solcast's download
    # of yesterday must not talk the plan out of it.
    if _solcast_configured(opts) and weather is not None:
        blend_state = DATA / "solcast_blend_state.json"
        try:
            try:
                was_on = not changed_site and data_store.read_json(blend_state).get(pv_method) is True
            except (OSError, ValueError, AttributeError):
                was_on = False
            pv_solcast = solcast_blend.learn(
                pv_log,
                audit,
                issue,
                pv_method,
                tz,
                was_on,
            )
            early = pv_solcast.get("early", False)
            if early and (weather_stale or not solcast_blend.fresh(solcast_block, issue)):
                pv_solcast.update(status="collecting", weight=0.0)
            try:
                # A provisional correction earns no hysteresis in the full weekly test.
                data_store.write_json(blend_state, {pv_method: not early and pv_solcast["status"] == "on"})
            except OSError:
                pass
            pv_solcast["available"] = solcast_block is not None
            pv_stage(
                "solcast",
                pv_solcast["status"] == "on",
                solcast_blend.blend(pv_p10, pv_p50, pv_p90, solcast_block, pv_solcast["weight"], early=early),
            )
        except Exception as exc:
            pv_solcast = None
            self_learning_error = self_learning_error or _failure(exc)

    # Ensemble spread (ensemble.py): logged every run; widens the band only
    # once the add-on's own measured week shows that it helps.
    pv_spread = np.full(len(starts_plan), np.nan)
    pv_ensemble: dict | None = None
    try:
        pv_spread = ensemble.spread(fetch_ensemble(site), starts_plan)
        pv_ensemble = ensemble.learn(pv_log, audit, issue)
        pv_ensemble["available"] = bool(np.isfinite(pv_spread).any())
        pv_stage(
            "ensemble",
            pv_ensemble["status"] == "on",
            ensemble.widen(pv_p10, pv_p50, pv_p90, pv_spread, pv_ensemble),
        )
    except Exception as exc:
        pv_ensemble = None
        self_learning_error = self_learning_error or _failure(exc)

    # Snow cuts the PV forecast (all quantiles) by the share of the array
    # it covers in each hour (snow.py).
    pv_p50_before_snow = list(pv_p50)
    # The depth of the snow is unknown, so the band opens: nothing in the
    # pessimistic scenario, no snow at all in the optimistic one.
    snow_left = snow.factor(snow_state, starts_plan)
    snow_applied = stage_on("snow")
    pv_stage(
        "snow",
        snow_applied,
        tuple(
            np.asarray(v, dtype=float) * snow.factor(snow_state, starts_plan, q)
            for q, v in (("p10", pv_p10), ("p50", pv_p50), ("p90", pv_p90))
        ),
    )
    if not snow_applied:
        snow_left = np.ones(len(starts_plan))
    snow_closed = snow_left <= 0.0
    # Share of the first day's snow-free sun that the snow takes away.
    sun_24h = float(np.sum(pv_p50_before_snow[:HORIZON_HOURS]))
    snow_loss_pct = (
        round(100.0 * (1.0 - float(np.sum(pv_p50[:HORIZON_HOURS])) / sun_24h))
        if snow_applied and sun_24h > 0 and (snow_left < 1.0).any()
        else 0
    )

    # Nowcast: the latest clean daylight hours against their forecast steer
    # the next four hours (fading), measured at most once in four hours.
    # Curtailed hours never count. Never let it break the plan.
    pv_p50_before_nowcast = list(pv_p50)
    pv_nowcast = None
    try:
        pv_nowcast = learning.nowcast_state(
            weather_models.scoped(DATA / f"pv_nowcast_{scope}.json", model),
            pv_log,
            audit,
            issue,
        )
        if pv_nowcast is not None:
            pv_stage(
                "nowcast",
                stage_on("nowcast"),
                learning.apply_nowcast(pv_nowcast, pv_p10, pv_p50, pv_p90, starts_plan),
            )
            if not stage_on("nowcast"):
                pv_nowcast = None  # measured and logged, not applied
    except Exception as exc:
        pv_nowcast = None
        self_learning_error = self_learning_error or _failure(exc)

    trace["alternatives"] = frames.get("trace", {})
    trace["weights"] = (comparison or {}).get("weights")
    trace["snow_confirmed"] = bool((snow_state or {}).get("held"))
    trace["before_selection_p50"] = np.round(pv_p50, 4).tolist()
    candidates.update(pv_scope=scope, pv_trace=trace)
    if weather is not None:
        try:
            geometry = pv_bundle.geometry if pv_bundle else site_pv_geometry({**opts, **site})
            if pv_bundle is None:
                inputs = pv_weather_frame(geometry, weather, starts_plan)
            shadow = dict(candidates, issue_utc=issue.isoformat(), starts_utc=[t.isoformat() for t in starts_plan],
                          pv={"p50": raw_pv[1]}, solcast=solcast_block)
            for name, col in (("physical_kw", "poa_forecast_kw"), ("cloud_pct", "cloud_cover_pct")):
                shadow[name] = [round(v, 4) if np.isfinite(v) else None for v in inputs[col]]
            actual, bounds = pv_observations(audit, opts.get("max_charge_kw"))
            scores = pv_lab.weights(pv_log, actual, issue)
            ceiling = np.minimum(geometry.kwp, 1.2 * clear_sky_power_kw(geometry, starts_plan + HALF_HOUR).to_numpy())
            recent = pv_lab.recent_mix(pv_log, actual, issue)
            mixed, corrected = pv_lab.predict(shadow, scores, recent, ceiling)
            # Keep the original curve even after promotion so rollback is scored fairly.
            shadow.update(baseline_kw=list(pv_p50), shadow_mix=mixed, shadow_nowcast=corrected)
            snow_active = bool((snow_left < 1.0).any())
            blocked = weather_stale or pv_method != "model" or snow_active
            key = trace["mppt_scope"]
            curve = None
            if key and not blocked:
                curve = mppt.predict(models_dir, key, _pv_planes(opts),
                                     weather, starts_plan)
            if curve is not None:
                # Score exactly the bounded curve that could be used by the planner.
                curve = np.clip(curve, pv_p10, pv_p90).tolist()
                candidates.update(mppt_key=key, shadow_mppt=curve)
                shadow["shadow_mppt"] = curve
            decisions = pv_lab.select(pv_log, actual, issue, tz, key if curve is not None else None)
            if blocked:
                for decision in decisions.values():
                    decision["model"] = "base"
            else:
                candidates["baseline_kw"] = list(pv_p50)
            selected = pv_lab.choose(shadow, decisions, pv_p10, pv_p90)
            trace["selection_p50"] = np.round(selected, 4).tolist()
            v3 = None
            if not blocked:
                if curve is not None:
                    shadow["mppt_key"] = key
                weather_dir = models_dir / PV_MODEL / "weather"
                if (weather_dir / "bundle.json").exists():
                    try:
                        alternative = data_store.load_model(PvQuantileBundle.load, weather_dir).predict(inputs).pv_p50_kw
                        if np.isfinite(alternative).all():
                            trace["weather_version"] = learning.bundle_version(weather_dir)
                            candidates["weather_kw"] = shadow["weather_kw"] = alternative.round(4).tolist()
                    except Exception as exc:
                        print(f"Weather challenger unavailable: {exc}", flush=True)
                if model == "auto":
                    shadow["ecmwf_kw"] = None
                    try:
                        shadow["ecmwf_kw"] = _ecmwf_curve(
                            models_dir / ECMWF_MODEL, frames.get("ecmwf"), opts, inverter_set
                        )
                    except Exception as exc:
                        print(f"ECMWF prediction skipped: {exc}", flush=True)
                try:
                    selected, paired, v3 = ensemble_v3.apply(
                        pv_log, shadow, actual, selected, pv_p10, pv_p90, site, bounds
                    )
                    trace["v3_p50"] = np.round(selected, 4).tolist()
                    candidates["v3_reference_kw"] = paired
                    for detail in v3.values():
                        for slot, kw in detail.pop("trial_kw", {}).items():
                            candidates.setdefault("v3_limited_kw", [None] * len(selected))[slot] = round(kw, 4)
                    if model == "auto" and v3:
                        selected, pure = ensemble_v3.blend_ecmwf(shadow, selected, paired, pv_p10, pv_p90, v3)
                        trace["hybrid_p50"] = np.round(selected, 4).tolist()
                        if shadow["ecmwf_kw"] is not None:
                            trace["ecmwf_version"] = learning.bundle_version(models_dir / ECMWF_MODEL)
                        selected = ensemble_v3.blend_cold(shadow, selected, paired, pv_p10, pv_p90, v3)
                        candidates.update(v3_kw=pure, ecmwf_kw=shadow["ecmwf_kw"])
                except Exception as exc:
                    print(f"Ensemble V3 unavailable: {exc}", flush=True)
            if not blocked:
                candidates.update(pv_p10_before_calibration=list(pv_p10),
                                  pv_p90_before_calibration=list(pv_p90),
                                  pv_ceiling_kw=np.round(ceiling, 4).tolist())
            elif weather_stale and pv_method == "model" and not snow_active:
                trace["nowcast"] = pv_nowcast is not None
                selected, trace["retained"] = ensemble_v3.retain_fresh(
                    pv_log, shadow, selected, pv_p10, pv_p90
                )
            summary = pv_lab.summary(shadow, selected, weather_stale)
            # Comparison only. The plan never reads this curve.
            if model == "auto" and pv_method == "model" and not snow_active:
                try:
                    simple = _simple_curve(trace["provider_p50"], frames.get("ecmwf"), models_dir / ECMWF_MODEL,
                                           geometry, site, opts, inverter_set, starts_plan)
                    if simple is not None:
                        candidates["simple_kw"] = simple
                    # Each row pairs both forecasts, so runs of earlier panel settings still count.
                    summary["simple"] = pv_lab.score_simple(log, actual, issue)
                    if simple is not None and None not in simple[:24]:
                        summary["simple"]["kwh"] = round(sum(simple[:24]), 2)
                except Exception as exc:
                    print(f"Simple average skipped: {exc}", flush=True)
            if not blocked:
                pv_p10, summary["lower"] = ensemble_v3.calibrate_lower(pv_log, shadow, actual, pv_p10)
                pv_p90, summary["upper"] = ensemble_v3.calibrate_upper(
                    pv_log, shadow, actual, pv_p90, ceiling
                )
            # Diagnostics only. Never substitute the trial for a planner input.
            try:
                summary["daily"] = pv_daily.observe(
                    pv_log, shadow, audit, {**site, "max_charge_kw": opts.get("max_charge_kw")},
                    tz, selected, pv_p10, pv_p90, blocked
                )
            except Exception as exc:
                print(f"Daily PV diagnostics skipped: {exc}", flush=True)
            if v3:
                summary["v3"] = v3
            if key:
                summary["mppt"] = round(sum(curve[:24]), 2) if curve is not None else None
            summary.update(selection=decisions, weather_model="sun_fraction" in getattr(pv_bundle, "features", ()))
            pv_p50 = selected
            if opts.get("tariff_enabled"):
                windows = optimize.cheap_runs(starts_plan, tz, optimize._cheap_windows(opts))
                if windows and windows[0][0] < HORIZON_HOURS:
                    # At noon the next 24 h still contain today's sun. Compare from the charge window.
                    offset = windows[0][0]
                    summary["night_agreement"] = pv_lab.summary(shadow, selected, weather_stale, offset)["agreement"]
            summary.update(mix=round(sum(mixed[:24]), 2), adaptive=round(sum(corrected[:24]), 2),
                           solcast_weight=(pv_solcast or {}).get("weight", 0) if solcast_block else None)
            candidates.update(physical_kw=shadow["physical_kw"], cloud_pct=shadow["cloud_pct"],
                              shadow_mix=mixed, shadow_nowcast=corrected, source_summary=summary)
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            print(f"PV experiment skipped: {exc}", flush=True)

    trace["final_p50"] = [round(float(v), 3) for v in pv_p50]
    pv_day = pv_day2 = None
    if weather is not None:
        pv_day = {
            q: round(float(np.sum(values[:HORIZON_HOURS])), 2)
            for q, values in (("p10", pv_p10), ("p50", pv_p50), ("p90", pv_p90))
        }
        pv_day2 = {
            q: round(float(np.sum(values[HORIZON_HOURS:])), 2)
            for q, values in (("p10", pv_p10), ("p50", pv_p50), ("p90", pv_p90))
        }
    return audit, Forecast(
        weather=weather,
        weather_name=weather_name,
        weather_stale=weather_stale,
        model=model,
        models_learning=models_learning,
        snow_state=snow_state,
        snow_error=snow_error,
        snow_left=snow_left,
        snow_closed=snow_closed,
        snow_applied=snow_applied,
        snow_loss_pct=snow_loss_pct,
        load_prediction=load_prediction,
        load_method=load_method,
        load_fallback_reason=load_fallback_reason,
        pv_p10=pv_p10,
        pv_p50=pv_p50,
        pv_p90=pv_p90,
        pv_method=pv_method,
        pv_fallback_reason=pv_fallback_reason,
        raw_load=raw_load,
        raw_pv=raw_pv,
        model_versions=model_versions,
        calibrations=calibrations,
        drift=drift,
        self_learning_error=self_learning_error,
        pv_stages=pv_stages,
        pv_checks=pv_checks,
        pv_solcast=pv_solcast,
        solcast_block=solcast_block,
        pv_ensemble=pv_ensemble,
        pv_spread=pv_spread,
        pv_nowcast=pv_nowcast,
        pv_p50_before_snow=pv_p50_before_snow,
        comparison=comparison,
        candidates=candidates,
        pv_p50_before_nowcast=pv_p50_before_nowcast,
        pv_day=pv_day,
        pv_day2=pv_day2,
    )


def _entity_state(entity: str | None) -> str | None:
    """An entity's state now; None when unset or unreadable."""
    if not entity:
        return None
    try:
        return str(ha_get(f"/api/states/{entity}")["state"])
    except Exception:
        return None


def _outage_reserve(
    opts: dict, site: dict, tz, audit: pd.DataFrame, issue: datetime, starts_plan,
    learned_hardware: dict, caps, forecast: Forecast, grid_sensor: str | None,
) -> OutageReserve:
    """The outage reserve per plan hour and the SOC floors that hold it.
    grid_sensor: the grid status entity's state now ("on": the grid is up)."""
    # State of health: entity id or a plain number ("99"); missing or
    # unreadable values keep the nominal 100 % and are flagged in the report.
    soh, soh_source = _battery_soh(opts)
    if opts.get("_soh_identified"):
        soh, soh_source = 1.0, "identified"

    memory = policy.memory_days(opts)
    settings = ReserveSettings(
        nominal_capacity_kwh=opts["capacity_kwh"],
        soh=soh,
        floor_soc=optimize.soc_bounds(opts)[0],
        max_soc=optimize.soc_bounds(opts)[1],
        discharge_efficiency=opts["discharge_efficiency"],
        cold_start_kw=cold_start_kw(audit),
        # Minimum autonomy: a reserve kept even with no outage series (0 = none).
        cold_start_hours=min(20.0, max(0.0, float(opts.get("reserve_cold_start_hours", 0.0)))),
        window_days=memory,
        quantile=policy.priority(opts)["reserve_quantile"],
        margin=0.0,
        decay_days=1.0e6,  # owner rule: full reserve while the series lives
        profile_mode="all_hours",
        site_timezone=site["time_zone"],
    )
    all_events = load_outage_events()
    # The grid is down right now: an open measured stretch (outage or not),
    # unless the grid sensor itself says the grid is up. The journal closes
    # a stretch only when new observations arrive; a recorder that went
    # quiet must not pause the inverter writes for good.
    grid_down = grid_sensor != "on" and any(
        e.source == "measured" and e.end is None for e in all_events
    )
    events, autonomous = policy.split_autonomous(all_events, issue, policy.autonomy_hours(opts))
    off_grid = next((e for e in autonomous if e.end is None), None) if grid_down else None
    observations = outage_load_observations(audit)
    plan = calculate_reserve(issue, events, observations, settings)
    # Outage series or quiet: only a live series earns an outage reserve.
    regime = policy.outage_regime(events, issue, memory)
    tuning = tuner.load(DATA)
    if tuner.due(DATA):
        try:
            tuning = tuner.tune(
                audit, learning.forecast_snapshot(DATA / "forecast_log.jsonl"), opts, tz, issue, soh
            )
            tuner.save(DATA, tuning)
        except Exception as error:  # tuning is advisory; the plan runs on the default mode
            print(f"autotune skipped: {error!r}", flush=True)
    # Extra margin on top of the series reserve, in hours of critical load:
    # the smallest the priority allows, or the tuner's pick under autotune.
    margin_hours = tuner.tuned_margin(opts, tuning) if regime["active"] else 0.0
    margin_kwh = margin_hours * plan.critical_load_kw / settings.discharge_efficiency
    # Informational only: energy to carry the whole house to the next hour
    # where pessimistic PV covers it. It is NOT a floor any more: that
    # deficit is economics, and the optimizer plans it with prices.
    steps = [
        ForecastStep(
            start=starts_plan[i].to_pydatetime(),
            hours=1.0,
            pv_p10_kw=float(forecast.pv_p10[i]),
            load_p90_kw=float(forecast.load_prediction["load_p90_kw"].iloc[i]),
        )
        for i in range(PLAN_HOURS)
    ]

    # Hours the live series hit get the series' outage energy. A finished
    # series leaves no risk hours behind: no protection against phantoms.
    risk = (
        outage_risk_profile(
            policy.recent_events(events, issue, memory),
            issue,
            site["time_zone"],
            min_events=RISK_MIN_EVENTS,
            min_days=RISK_MIN_DAYS,
        )
        if regime["active"]
        else None
    )
    reserve_by_hour = [plan.reserve_kwh + margin_kwh] * PLAN_HOURS
    if opts.get("autotune") and learned_hardware:
        reserve_by_hour = hardware.reshape_reserve(
            reserve_by_hour,
            starts_plan,
            tz,
            learned_hardware.get("critical_profile_kw"),
            plan.duration_hours,
            settings.cold_start_hours,
            settings.discharge_efficiency,
        )
    risk_windows: list[str] = []
    if risk is not None and any(risk.risk_hours):
        risk_energy = (
            plan.critical_load_kw * risk.duration_p90_hours / settings.discharge_efficiency
        )
        for i in range(PLAN_HOURS):
            local_hour = starts_plan[i].astimezone(tz).hour
            if risk.risk_hours[local_hour]:
                reserve_by_hour[i] = max(reserve_by_hour[i], risk_energy)
        start_hour = None
        for hour in range(25):  # group consecutive risky hours into windows
            risky = hour < 24 and risk.risk_hours[hour]
            if risky and start_hour is None:
                start_hour = hour
            elif not risky and start_hour is not None:
                risk_windows.append(f"{start_hour:02d}–{hour:02d}")
                start_hour = None

    # PV-aware layer: where the pessimistic solar forecast covers part of the
    # critical load inside the outage window, the battery reserve for those
    # hours shrinks accordingly (never below the cold-start baseline, never
    # above the outage-statistics value).
    if opts.get("reserve_pv_aware", True):
        baseline_kwh = (
            settings.cold_start_hours * settings.cold_start_kw / settings.discharge_efficiency
        )
        reserve_by_hour = pv_aware_reserve(
            reserve_by_hour,
            forecast.pv_p10,
            plan.duration_hours,
            settings.discharge_efficiency,
            baseline_kwh,
        )

    profile = floor_profile(steps, reserve_by_hour, settings)  # advisory figures only
    # The hard floor is the outage reserve alone, rounded UP to the
    # inverter's step: rounding down would shave the reserve.
    reserve_shortfall_kwh = max(settings.floor_for_energy(kwh)[1] for kwh in reserve_by_hour)
    floors_plan = [caps.ceil_soc(settings.floor_for_energy(kwh)[0]) for kwh in reserve_by_hour]
    floors = floors_plan[:HORIZON_HOURS]  # advisory/report day; plan horizon is longer
    recommended_floor = floors[0]  # binding constraint is the current hour
    # Outage reserve alone, as device SOC per hour: the hard lower bound of
    # every TOU zone (see optimize.zone_targets / recommend_zone_socs).
    reserve_floors_plan = [settings.floor_for_energy(kwh)[0] for kwh in reserve_by_hour]
    return OutageReserve(
        soh=soh,
        soh_source=soh_source,
        memory=memory,
        settings=settings,
        grid_down=grid_down,
        events=events,
        off_grid=off_grid,
        plan=plan,
        regime=regime,
        tuning=tuning,
        margin_hours=margin_hours,
        margin_kwh=margin_kwh,
        risk=risk,
        stats=policy.outage_stats(events, datetime.now(UTC)),
        risk_windows=risk_windows,
        reserve_by_hour=reserve_by_hour,
        profile=profile,
        reserve_shortfall_kwh=reserve_shortfall_kwh,
        floors_plan=floors_plan,
        floors=floors,
        recommended_floor=recommended_floor,
        reserve_floors_plan=reserve_floors_plan,
    )


def _log_forecast(issue: datetime, starts_plan, forecast: Forecast, reserve: OutageReserve) -> None:
    """Append this run's raw forecasts and what the plan used to the forecast
    log (self-correction, the tuner and the day-ahead sensors read it)."""
    try:
        learning.append_forecast_log(
            DATA / "forecast_log.jsonl",
            learning.log_entry(
                issue,
                starts_plan,
                forecast.raw_load,
                forecast.load_method,
                forecast.raw_pv,
                forecast.pv_method,
                reserve.reserve_by_hour,
                versions=forecast.model_versions,
                extras={
                    **forecast.candidates,
                    "outage_regime": bool(reserve.regime["active"]),
                    "load_fallback_reason": forecast.load_fallback_reason,
                    # Without weather the planner assumes zero PV. It isn't a forecast.
                    "pv_available": forecast.pv_day is not None,
                    "critical_kw": round(float(reserve.plan.critical_load_kw), 4),
                    "margin_hours": reserve.margin_hours,
                    # Already inside reserve_kwh_by_hour; the tuner takes it out
                    # before it replays its own margin candidates.
                    "margin_kwh": round(float(reserve.margin_kwh), 4),
                    # What the plan used (after self-correction), for the
                    # day-ahead sensors.
                    "pv_p50_used": [round(float(v), 3) for v in forecast.pv_p50],
                    # Self-corrected but before the nowcast: what the next
                    # nowcast is measured against, so it never compounds.
                    "pv_p50_before_nowcast": [round(float(v), 3) for v in forecast.pv_p50_before_nowcast],
                    # Before the snow closure: what production is checked
                    # against to reopen the forecast.
                    "pv_p50_before_snow": [round(float(v), 3) for v in forecast.pv_p50_before_snow],
                    "pv_p10_used": [round(float(v), 3) for v in forecast.pv_p10],
                    # What each PV correction made of the band it received,
                    # also when switched off: judged once the hours are measured.
                    "pv_stages": forecast.pv_stages,
                    "pv_ensemble_spread": [
                        None if not np.isfinite(v) else round(float(v), 4) for v in forecast.pv_spread
                    ],
                    "pv_p90_used": [round(float(v), 3) for v in forecast.pv_p90],
                    **{
                        f"load_{q}_used": [
                            round(float(v), 3) for v in forecast.load_prediction[f"load_{q}_kw"].iloc[:PLAN_HOURS]
                        ]
                        for q in ("p10", "p50", "p90")
                    },
                    **({"solcast": forecast.solcast_block} if forecast.solcast_block else {}),
                },
            ),
        )
    except OSError:
        pass


def _inverter_view(
    opts: dict, ent: dict, audit: pd.DataFrame, issue: datetime, starts, tz, caps,
    reserve: OutageReserve,
) -> InverterView:
    """The inverter as read now (battery, zones, SOC floor), what blocks a
    write, and the zones the reserve would raise."""
    floor_entity = ent["floor_input"]
    floor_warning: str | None = None
    current_floor = optimize.soc_bounds(opts)[0]
    if floor_entity:
        try:
            current_floor = float(ha_get(f"/api/states/{floor_entity}")["state"]) / 100.0
        except Exception:
            floor_warning = f"сущность порога SOC ({floor_entity}) недоступна"
    battery_now, programs, inverter_notes = inverter_state(ent, audit, issue)
    if caps.grid_charge_template.strip() and not caps.grid_charge_entities():
        # Zone targets written without their flags would be charge targets
        # nobody switches: say so and write nothing, as with the zone templates.
        inverter_notes.append(
            "шаблон флагов заряда из сети неверен (нужен {n}, своя сущность на каждую зону)"
        )
    master_notes = list(inverter_notes)
    try:
        # The panel checks this on save; the Supervisor's Configuration tab
        # does not. An invalid set still plans, but writes nothing.
        settings_lists.check_topology(opts)
    except ValueError as exc:
        inverter_notes.append(str(exc))
    programs_by_inverter: dict[int, list[dict]] | None = None
    if ent["topology"] == "independent":
        programs_by_inverter, extra_notes = inverter_programs(ent)
        inverter_notes += extra_notes
    elif ent["topology"] == "parallel":
        programs_by_inverter = {0: programs}
    if ent["topology"] != "single" and not ent.get("banks"):
        inverter_notes += shared_battery_check(ent, float(opts["capacity_kwh"]))
    recommend_zone_socs(
        programs, reserve.floors, reserve.reserve_floors_plan[:HORIZON_HOURS], starts, tz, caps.soc_step_pct
    )
    would_raise = [
        p
        for p in programs
        if p.get("recommended_soc_pct") is not None
        and p["soc_pct"] < p["recommended_soc_pct"]
    ]
    return InverterView(
        floor_warning=floor_warning,
        current_floor=current_floor,
        battery_now=battery_now,
        programs=programs,
        inverter_notes=inverter_notes,
        master_notes=master_notes,
        programs_by_inverter=programs_by_inverter,
        would_raise=would_raise,
    )


def _bms_calibration(
    opts: dict, audit: pd.DataFrame, issue: datetime, starts, tz,
    reserve: OutageReserve, inverter: InverterView,
) -> BmsCalibration:
    """The BMS calibration charge, when due: the zones that carry it and the
    plan floors with the full charge at the end of the night window."""
    floors_plan = reserve.floors_plan
    # BMS calibration: not full for calibration_interval_days -> charge to
    # 100 % in the next night window (the optimizer plans it as a floor at
    # the window's end; the zones covering it get 100 % and grid charge).
    calib = calibration.status(audit, float(inverter.battery_now) / 100.0, issue, opts)
    calib_window = calibration.night_window(starts, tz, opts) if calib["due"] else []
    calib_zones = (
        calibration.zones_in_window(inverter.programs, starts, tz, calib_window) if calib_window else set()
    )
    full_soc = optimize.soc_bounds(opts)[1]
    if calib_window and not calib_zones:
        # No zone lies wholly inside the window (yet): nothing would carry the
        # charge, so the plan is not asked for it and the report does not
        # promise it. The zone in effect qualifies once the window has begun.
        calib["no_zone"] = True
        calib_window = []
    if calib_window:
        calib["window_local"] = (
            f"{starts[calib_window[0]].tz_convert(tz):%H:%M}–"
            f"{(starts[calib_window[-1]] + pd.Timedelta(hours=1)).tz_convert(tz):%H:%M}"
        )
        calib["zones"] = sorted(calib_zones)
        floors_plan = list(floors_plan)
        floors_plan[calib_window[-1]] = max(floors_plan[calib_window[-1]], full_soc)
        for program in inverter.programs:
            if program["n"] in calib_zones:
                program["recommended_soc_pct"] = round(full_soc * 100)
    return BmsCalibration(
        calib=calib,
        calib_zones=calib_zones,
        full_soc=full_soc,
        floors_plan=floors_plan,
    )


def _optimize(
    opts: dict, starts_plan, forecast: Forecast, reserve: OutageReserve,
    inverter: InverterView, bms: BmsCalibration,
) -> tuple[dict | None, str | None]:
    """The optimizer's plan (or None) and its error, if it failed."""
    # MILP layer: optimize the 48 h horizon against the tariff and the
    # floating floor; only the first day is applied or reported. Battery
    # energy capacity is scaled by the measured SoH so kWh accounting inside
    # the solver matches the real pack. Advisory only — never let it break
    # the daily plan.
    optimizer_plan = None
    optimizer_error = None
    if opts.get("optimizer_enabled", True):
        try:
            load_p50 = [
                float(forecast.load_prediction["load_p50_kw"].iloc[i]) for i in range(PLAN_HOURS)
            ]
            opt_opts = dict(opts, capacity_kwh=float(opts["capacity_kwh"]) * reserve.soh)
            # Risk may shift the solar scenario but never reduces the reserve floor.
            summary = forecast.candidates.get("source_summary", {})
            scenario = policy.night_scenario(
                opts, float(inverter.battery_now) / 100, reserve.reserve_floors_plan,
                bool(reserve.regime["active"] or reserve.grid_down),
                summary.get("night_agreement", summary.get("agreement", "unknown")),
            )
            pv_by_q = {"p10": forecast.pv_p10, "p50": forecast.pv_p50, "p90": forecast.pv_p90}
            optimizer_plan = optimize.run_plan(
                starts_plan, forecast.pv_p50, load_p50, bms.floors_plan,
                float(inverter.battery_now) / 100.0, inverter.programs, opt_opts,
                reserve_floors=reserve.reserve_floors_plan,
                pv_scenario_kw=list(pv_by_q[scenario["pv"]]),
                load_scenario_kw=[
                    float(forecast.load_prediction[f"load_{scenario['load']}_kw"].iloc[i])
                    for i in range(PLAN_HOURS)
                ],
            )
            if optimizer_plan is not None:
                optimizer_plan["night_scenario"] = dict(scenario)
        except Exception as exc:
            optimizer_plan = None
            optimizer_error = _failure(exc)
    if optimizer_plan is not None and bms.calib_zones:
        for target in optimizer_plan["zone_targets"]:
            if target["n"] in bms.calib_zones:
                target["optimal_soc_pct"] = round(bms.full_soc * 100)
    return optimizer_plan, optimizer_error


def _outlook(
    opts: dict, starts, tz, forecast: Forecast, reserve: OutageReserve,
    inverter: InverterView, optimizer_plan: dict | None,
) -> tuple[list[dict], float | None, dict | None]:
    """Flexible-load starts, the battery's autonomy now, and the outage in
    progress (if any)."""
    # Flexible loads: the best start inside each load's window, on the sun
    # the plan expects to curtail first, then on plain surplus.
    load_p50_day = forecast.load_prediction["load_p50_kw"].to_numpy()[:HORIZON_HOURS]
    surplus = np.maximum(np.asarray(forecast.pv_p50[:HORIZON_HOURS]) - load_p50_day, 0.0)
    curtail = (
        (optimizer_plan or {}).get("p_curtail_kw") or [0.0] * PLAN_HOURS
    )[:HORIZON_HOURS]
    flexible = deferrable.recommend(
        list(opts.get("deferrable_loads") or []), starts, tz, curtail, surplus
    )
    autonomy_hours = autonomy(
        float(inverter.battery_now) / 100.0,
        optimize.soc_bounds(opts)[0],
        float(opts["capacity_kwh"]) * reserve.soh,
        reserve.settings.discharge_efficiency,
        reserve.plan.critical_load_kw,
    )
    outage_now = policy.outage_in_progress(
        reserve.events,
        datetime.now(UTC),
        reserve.memory,
        policy.priority(opts)["reserve_quantile"],
        soc=float(inverter.battery_now) / 100.0,
        min_soc=optimize.soc_bounds(opts)[0],
        capacity_kwh=float(opts["capacity_kwh"]) * reserve.soh,
        discharge_efficiency=reserve.settings.discharge_efficiency,
        critical_kw=reserve.plan.critical_load_kw,
        pv_kw=list(forecast.pv_p10),
    )
    return flexible, autonomy_hours, outage_now


def _grid_charge_flags(
    opts: dict, ent: dict, caps, starts, tz, forecast: Forecast, reserve: OutageReserve,
    inverter: InverterView, bms: BmsCalibration, optimizer_plan: dict | None,
) -> list[dict]:
    """The grid-charge flag each zone should have, with its current state."""
    # Apply mode (off by default): write the plan into the inverter through
    # Home Assistant services. Optimizer zone targets win when available,
    # otherwise the heuristic per-zone floors. Exception: when the optimizer
    # relaxed the requested floor profile (floor_relaxed), its zone targets
    # were computed against the flat min-SOC band — writing them would
    # silently drop the outage reserve (e.g. requested 80 %, written 20 %),
    # so the heuristic floors are applied instead. Writes happen only when
    # the change is at least one inverter SOC step — no churn on rounding
    # noise. Every write is read back: HTTP 200 only means HA accepted the
    # service call, not that the inverter applied the value.
    grid_charge = []
    if caps.controls_grid_charge:
        grid_charge = adapter.grid_charge_plan(
            inverter.programs,
            starts,
            tz,
            opts,
            reserve.reserve_floors_plan[:HORIZON_HOURS],
            forecast.pv_p10[:HORIZON_HOURS],
            (optimizer_plan or {}).get("soc_opt"),
            float(inverter.battery_now) / 100.0,
        )
        for item in grid_charge:
            if item["n"] in bms.calib_zones:
                item["desired"], item["reason"] = True, "калибровка BMS: заряд до 100%"
                item["reason_en"] = "BMS calibration: charge to 100%"
            entity = ent["tou_grid_charge"][item["n"] - 1]
            item["entity"] = entity
            try:
                state = ha_get(f"/api/states/{entity}")
                item["current"] = str(state["state"])
                item["options"] = list((state.get("attributes") or {}).get("options") or [])
            except Exception:
                item["current"] = None
            if item["current"] in (None, "", "unavailable", "unknown") and ent["topology"] != "independent":
                # inverter_programs says the same for every independent inverter.
                inverter.inverter_notes.append(f"флаг заряда из сети, зона {item['n']} недоступен")
            item["target_state"] = adapter.flag_state(item, opts)
    return grid_charge


def _apply(
    opts: dict, ent: dict, caps, issue: datetime, starts, tz, reserve: OutageReserve,
    inverter: InverterView, bms: BmsCalibration, optimizer_plan: dict | None,
    grid_charge: list[dict], scheduled: bool, load_p90: list[float],
) -> Writes:
    """Write the plan into the inverter (apply mode) under the write rules,
    and read every write back."""
    applied: list[str] = []
    applied_zones: list[tuple[int, int]] = []  # confirmed zone SOC writes, for the summary
    applied_flags: list[tuple[int, str]] = []  # confirmed grid-charge writes, for the summary
    apply_errors: list[str] = []
    deferred = 0
    held_commands = []
    # The optimizer is on but gave no usable plan (an error, an infeasible or
    # a relaxed solve): the stand-in targets may raise a zone, never lower it:
    # one failed solve must not wipe the night charge target.
    stand_in_plan = bool(opts.get("optimizer_enabled", True)) and (
        optimizer_plan is None or bool(optimizer_plan.get("floor_relaxed"))
    )
    # ... but not for ever: zones only ever raised would stay at the highest
    # value seen (100 % after a calibration). After a day without a plan of
    # the optimizer the stand-in targets are written like a plan.
    stand_in_plan = _stand_in_holds(stand_in_plan, issue)
    if opts.get("apply_mode", False) and inverter.inverter_notes:
        # Never write zones planned on a stand-in SOC or zone layout.
        apply_errors.append("запись пропущена: " + "; ".join(inverter.inverter_notes))
    elif opts.get("apply_mode", False) and reserve.grid_down:
        # Without the grid the inverter discharges to its shutdown SOC
        # whatever the zones say: a write now only wears its memory. The run
        # that the grid's return starts writes what is needed then.
        pass
    elif opts.get("apply_mode", False):
        zone_pct = {}
        if optimizer_plan is not None and not optimizer_plan.get("floor_relaxed"):
            for t in optimizer_plan["zone_targets"]:
                if t.get("optimal_soc_pct") is not None:
                    zone_pct[t["n"]] = t["optimal_soc_pct"]
        else:
            for p in inverter.programs:
                if p.get("recommended_soc_pct") is not None:
                    zone_pct[p["n"]] = p["recommended_soc_pct"]
        # Bounds on the inverter's own step: a value between two steps reads
        # back rounded and would be sent again on every run.
        step = max(1, int(caps.soc_step_pct))
        min_pct = math.ceil(int(round(optimize.soc_bounds(opts)[0] * 100)) / step) * step
        max_pct = max(min_pct, math.floor(int(round(optimize.soc_bounds(opts)[1] * 100)) / step) * step)
        zone_pct = {n: min(max(int(round(v)), min_pct), max_pct) for n, v in zone_pct.items()}
        # One plan for every inverter. Single and parallel write the master
        # only (parallel slaves follow it); independent writes each inverter
        # that is off the plan, then retries an unconfirmed write once.
        independent = ent["topology"] == "independent"
        windows = optimize.zone_windows(inverter.programs, starts, tz)
        zone_reserve = {
            n: min(
                optimize.reserve_floor_pct(
                    reserve.reserve_floors_plan[:HORIZON_HOURS], zone.window, caps.soc_step_pct
                ),
                max_pct,
            )
            for n, zone in windows.items()
            if zone is not None
        }
        write_now = datetime.now(UTC)
        state = _write_state()
        rules = write_rules(
            state, windows, starts, tz, opts, write_now, zone_reserve, bms.calib_zones, scheduled
        )
        if rules.reduce_writes:
            soc_low, capacity_low = weakest_battery(
                ent, float(inverter.battery_now), float(opts["capacity_kwh"]) * reserve.soh
            )
            rules = dataclasses.replace(
                rules,
                ample_pct=ample_pct(soc_low, load_p90, starts[0], write_now, opts, capacity_low),
                charge=frozenset(
                    [t["n"] for t in (optimizer_plan or {}).get("zone_targets", []) if t.get("charge_target")]
                    + [flag["n"] for flag in grid_charge if flag["desired"]]
                ),
            )
        items, deferred = write_targets(
            ent,
            inverter.programs_by_inverter if independent else {0: inverter.programs},
            zone_pct,
            grid_charge,
            caps.soc_step_pct,
            opts,
            raise_only=stand_in_plan,
            rules=rules,
            held_commands=held_commands,
        )
        confirmed, errors = execute_writes(items, caps.soc_step_pct, retry=independent)
        apply_errors += errors
        try:
            data_store.write_json(
                DATA / INVERTER_WRITES, record_writes(state, items, confirmed, rules, write_now, tz)
            )
        except OSError:
            apply_errors.append("Не удалось сохранить журнал команд инвертора")
        for item in confirmed:
            applied.append(item["prefix"] + item["ok"])
            # The summary is for the whole set: one entry per zone.
            if item["label"].startswith("зона "):
                if item["n"] not in [n for n, _ in applied_zones]:
                    applied_zones.append((item["n"], round(float(item["expected"]))))
            elif item["n"] not in [n for n, _ in applied_flags]:
                applied_flags.append((item["n"], str(item["expected"])))
    return Writes(
        applied=applied,
        applied_zones=applied_zones,
        applied_flags=applied_flags,
        apply_errors=apply_errors,
        deferred=deferred,
        held_commands=held_commands,
    )


def _series_hold_until(regime: dict, tz) -> str | None:
    """Local date the live outage series holds the reserve until, if any."""
    if not (regime["active"] and regime["series_until_utc"]):
        return None
    return datetime.fromisoformat(regime["series_until_utc"]).astimezone(tz).date().isoformat()


def _load_kwh(load_prediction: pd.DataFrame, hours: slice) -> dict:
    """Forecast load in kWh over the given plan hours, per quantile."""
    return {
        q: round(float(load_prediction[f"load_{q}_kw"].iloc[hours].sum()), 2)
        for q in ("p10", "p50", "p90")
    }


def _apply_title(facts: RunFacts) -> str:
    """Report a write only when at least one command was confirmed."""
    writes = facts.writes
    if writes.apply_errors:
        status = "записан частично, есть ошибки" if writes.applied else "запись не подтверждена"
    elif facts.reserve.grid_down:
        status = "сети нет, в инвертор не пишу"
    elif writes.applied:
        status = "записан в инвертор"
    elif writes.held_commands:
        status = "изменения отложены"
    else:
        status = "изменений нет"
    return f"План батареи на {facts.issue.astimezone(facts.tz):%d.%m} — {status}"


def _detail_lines(facts: RunFacts) -> list[str]:
    """The full list of plan details (the report's "notification")."""
    forecast = facts.forecast
    reserve = facts.reserve
    inverter = facts.inverter
    bms = facts.bms
    writes = facts.writes
    pv_line = (
        f"• Солнце 24 ч, кВт·ч: P50 {forecast.pv_day['p50']} (пессимистично P10 {forecast.pv_day['p10']})"
        if forecast.pv_day is not None
        else "• Солнце: прогноз недоступен (нет интернета и архива) — считаем худший случай 0 кВт·ч"
    )
    snow_line = None
    if forecast.snow_applied and (forecast.snow_state or {}).get("held"):
        snow_line = (
            "• Снег на панелях: выработки почти нет, прогноз солнца обнулён, "
            "пока она не покажет, что панели очистились"
        )
    elif forecast.snow_applied and forecast.snow_loss_pct > 0:
        depth_cm = float((forecast.snow_state or {}).get("depth_cm") or 0.0)
        layer = f" (слой ≈{_ru(depth_cm)} см)" if 0.0 < depth_cm < snow.OPAQUE_CM else ""
        snow_line = (
            f"• Снег на панелях{layer}: ожидаемый прогноз солнца на 24 ч снижен на {forecast.snow_loss_pct}% "
            "по погоде и наклону панелей. Пессимистичный сценарий — без солнца, пока снег не сойдёт, "
            "оптимистичный — как без снега; выработка уточнит раньше"
        )
    elif (forecast.snow_state or {}).get("unmeasured"):
        snow_line = (
            "• ⚠️ Шёл снег, но выработка панелей не измеряется: прогноз солнца не обнулён. "
            "Проверьте датчики мощности солнца у каждого инвертора"
        )
    elif (forecast.snow_left < 1.0).any() and (forecast.snow_state or {}).get("future_snowfall_utc"):
        snow_line = (
            f"• Ожидается снег с {pd.Timestamp(forecast.snow_state['future_snowfall_utc']).astimezone(facts.tz):%d.%m %H:%M}: "
            "прогноз солнца после него снижен, пока снег не сойдёт с панелей"
        )
    if facts.apply_mode:
        head = _apply_title(facts) + ":"
    else:
        head = f"Теневой план на {facts.issue.astimezone(facts.tz):%d.%m} (без записи в инвертор):"
    lines = [
        head,
        *([outage_now_line(facts.outage_now)] if facts.outage_now else []),
        *([off_grid_line(reserve.off_grid, facts.issue)] if reserve.off_grid else []),
        f"• Нагрузка 24 ч, кВт·ч: P50 {facts.load_day['p50']} (P10 {facts.load_day['p10']} … P90 {facts.load_day['p90']})",
        pv_line,
        *([snow_line] if snow_line else []),
        _reserve_line(reserve.regime, reserve.plan, reserve.margin_hours, facts.hold_until, reserve.settings.cold_start_hours)
        + ("" if reserve.soh >= 0.999 else f", SoH батареи {reserve.soh:.0%}"),
        f"• Пол SOC плавающий: сейчас {reserve.recommended_floor:.0%}, "
        f"диапазон суток {min(reserve.floors):.0%}–{max(reserve.floors):.0%} "
        f"(инвертор держит {inverter.current_floor:.0%}, {facts.delta_pp:+d} п.п.), батарея сейчас {inverter.battery_now}%",
    ]
    if forecast.pv_day2 is not None:
        deficit2 = round(facts.load_day2["p50"] - forecast.pv_day2["p50"], 2)
        outlook = (
            "солнце перекрывает нагрузку"
            if deficit2 <= 0
            else f"дефицит {deficit2} кВт·ч — учтён в сегодняшнем плане"
        )
        lines.append(
            f"• Завтра: нагрузка P50 {facts.load_day2['p50']} кВт·ч, солнце P50 {forecast.pv_day2['p50']} "
            f"кВт·ч — {outlook}"
        )
    if inverter.floor_warning:
        lines.append(
            f"• Внимание: {inverter.floor_warning} — текущий порог показан как минимум SOC"
        )
    if reserve.risk_windows:
        lines.append(
            f"• По журналу отключения чаще всего в {', '.join(reserve.risk_windows)} ч — "
            f"резерв в эти часы поднят ({reserve.risk.outages_count} отключений за "
            f"{reserve.risk.days_observed:.0f} дней наблюдений)"
        )
    if inverter.would_raise:
        zones = ", ".join(
            f"зона {p['n']} ({p['from'][:5]}) {p['soc_pct']:.0f}→{p['recommended_soc_pct']:.0f}%"
            for p in inverter.would_raise
        )
        lines.append(f"• Подняла бы SOC зон TOU: {zones}")
    else:
        lines.append("• Зоны TOU: без изменений")
    if facts.optimizer_plan is not None:
        horizon_h = facts.optimizer_plan.get("horizon_hours", HORIZON_HOURS)
        day1_cost = facts.optimizer_plan.get("cost_plan_day1")
        if day1_cost is None:
            day1_cost = facts.optimizer_plan["cost_plan"]
        opt_line = (
            f"• Оптимизатор (MILP, горизонт {horizon_h} ч): сегодня обойдётся в {day1_cost:.1f}"
        )
        savings_day1 = facts.optimizer_plan.get("savings_day1")
        if savings_day1 is not None:
            opt_line += (
                f", без батареи было бы {facts.optimizer_plan['cost_baseline_day1']:.1f} — "
                f"экономия {savings_day1:.1f}"
            )
        elif facts.optimizer_plan.get("savings") is not None:
            opt_line += (
                f", без батареи было бы {facts.optimizer_plan['cost_baseline']:.1f} — "
                f"экономия {facts.optimizer_plan['savings']:.1f}"
            )
        if facts.optimizer_plan.get("tariff_enabled"):
            opt_line += " (в тарифных единицах)"
        lines.append(opt_line)
        scenario = facts.optimizer_plan.get("night_scenario")
        if facts.optimizer_plan.get("tariff_enabled") and scenario:
            mode = str(facts.opts.get("priority_mode", policy.DEFAULT_PRIORITY))
            day = {"p90": "оптимистичный", "p50": "средний"}.get(scenario["pv"], "пессимистичный")
            lines.append(
                f"• Ночной заряд рассчитан на {day} день: солнце {scenario['pv'].upper()}, "
                f"нагрузка {scenario['load'].upper()} (приоритет {mode})"
            )
        if facts.optimizer_plan["grid_charge_kwh_cheap"] >= 0.3:
            lines.append(
                f"• Ночная зарядка из сети по дешёвому тарифу: "
                f"{facts.optimizer_plan['grid_charge_kwh_cheap']:.1f} кВт·ч"
                + (
                    f" (из них {facts.optimizer_plan['night_margin_kwh']:.1f} — запас "
                    "сверх среднего прогноза под сценарий приоритета)"
                    if facts.optimizer_plan.get("night_margin_kwh", 0.0) >= 0.3
                    else ""
                )
            )
        if facts.optimizer_plan["floor_relaxed"]:
            relaxed_note = (
                "• Оптимизатор: плавающий пол недостижим по прогнозу — "
                "план посчитан с плоским минимумом SOC"
            )
            if facts.apply_mode:
                relaxed_note += ". Для зон используются расчётные минимумы SOC"
            lines.append(relaxed_note)
        zone_changes = [
            t
            for t in facts.optimizer_plan["zone_targets"]
            if t.get("optimal_soc_pct") is not None
            and abs(t["optimal_soc_pct"] - t["soc_pct"]) >= facts.caps.soc_step_pct
        ]
        # When the relaxed targets are not applied (reserve protection), do
        # not present them as the plan's zone targets.
        if zone_changes and not (facts.apply_mode and facts.optimizer_plan["floor_relaxed"]):
            zones = ", ".join(
                f"зона {t['n']} ({t['from'][:5]}) {t['soc_pct']:.0f}→{t['optimal_soc_pct']:.0f}%"
                for t in zone_changes
            )
            lines.append(f"• Целевые SOC зон от оптимизатора: {zones}")
    elif facts.opts.get("optimizer_enabled", True):
        lines.append("• Оптимизатор: расчёт не удался, действует эвристика пола SOC")
    if reserve.reserve_shortfall_kwh > 0.05:
        lines.append(
            "• Внимание: резерв на отключение не помещается в батарею, нехватка "
            f"{reserve.reserve_shortfall_kwh:.1f} кВт·ч"
        )
    if facts.apply_mode and reserve.grid_down:
        lines.append(GRID_DOWN_LINE)
    elif facts.apply_mode:
        if writes.applied:
            lines.append(f"• Записано в инвертор: {', '.join(writes.applied)}")
        if writes.deferred:
            lines.append(deferred_line(writes.deferred, facts.scheduled))
        lines.extend(held_lines(writes.held_commands))
        if writes.apply_errors:
            lines.append(f"• Ошибка записи: {', '.join(writes.apply_errors)}")
    if forecast.models_learning:
        lines.append(
            "• Модели прогноза ещё обучаются на данных этого объекта — "
            "пока используется упрощённый прогноз; точность вырастет через несколько дней"
        )
    if facts.entity_note is not None:
        lines.append(facts.entity_note)
    if forecast.weather_stale and forecast.weather_name is not None:
        lines.append(
            f"• Погода: интернет недоступен, взят архивный снапшот {forecast.weather_name}"
        )
    tuning_note = _tuning_note(reserve.tuning, reserve.margin_hours, bool(facts.opts.get("autotune")), reserve.regime["active"])
    if tuning_note is not None:
        lines.append(tuning_note)
    hardware_note = _hardware_note(facts.configured, facts.learned_hardware, facts.autotune_notes)
    if hardware_note is not None:
        lines.append(hardware_note)
    if bms.calib.get("window_local"):
        since = bms.calib["days_since_full"]
        lines.append(
            "• Калибровка BMS: "
            + (f"до 100% батарея не заряжалась {since:.0f} дн." if since is not None else "полного заряда в истории нет")
            + f" — заряд до 100% в {bms.calib['window_local']}"
        )
    if facts.autonomy_hours is not None:
        lines.append(
            f"• Автономия сейчас: ~{facts.autonomy_hours:.1f} ч критической нагрузки "
            f"({reserve.plan.critical_load_kw:.2f} кВт)"
        )
    for item in facts.flexible:
        lines.append(_deferrable_line(item))
    learning_note = _self_learning_note(forecast.calibrations, forecast.drift)
    if learning_note is not None:
        lines.append(learning_note)
    checks_note = _pv_checks_note(forecast.pv_checks, forecast.pv_ensemble, forecast.pv_solcast)
    if checks_note is not None:
        lines.append(checks_note)
    retrain_note = _retrain_note()
    if retrain_note is not None:
        lines.append(retrain_note)
    pvf_note = _plan_vs_fact_note()
    if pvf_note is not None:
        lines.append(pvf_note)
    return lines


def _summary_lines(facts: RunFacts) -> list[str]:
    """The short summary: the decision, what changed, the forecast, and
    warnings only when present (the notification and the panel's top)."""
    forecast = facts.forecast
    reserve = facts.reserve
    inverter = facts.inverter
    bms = facts.bms
    writes = facts.writes
    # Short summary for the notification and the top of the plan details:
    # the decision, what changed, the forecast, and warnings only when present.
    # The full list above stays in the report ("notification") for the panel.
    zone_starts = {p["n"]: str(p["from"]) for p in inverter.programs}
    if facts.apply_mode:
        title = _apply_title(facts)
    else:
        title = f"Теневой план на {facts.issue.astimezone(facts.tz):%d.%m} — в инвертор ничего не записано"
    summary = [
        title,
        *([outage_now_line(facts.outage_now)] if facts.outage_now else []),
        *([off_grid_line(reserve.off_grid, facts.issue)] if reserve.off_grid else []),
        *([GRID_DOWN_LINE] if facts.apply_mode and reserve.grid_down else []),
    ]
    battery_line = f"• Батарея сейчас {inverter.battery_now}%"
    if facts.autonomy_hours is not None:
        battery_line += f", при отключении сети хватит ≈{facts.autonomy_hours:.0f} ч"
    summary.append(battery_line)
    if round(reserve.recommended_floor * 100) == round(inverter.current_floor * 100):
        summary.append(f"• Минимум заряда {reserve.recommended_floor:.0%} — как сейчас в инверторе")
    else:
        summary.append(
            f"• Минимум заряда по плану {reserve.recommended_floor:.0%} (в инверторе сейчас {inverter.current_floor:.0%})"
        )
    if facts.apply_mode:
        written = []
        if writes.applied_zones:
            written.append(f"зоны {compact_zones(writes.applied_zones, zone_starts)}")
        for n, state in writes.applied_flags:
            word = {"on": "включён", "off": "выключен"}.get(str(state), str(state))
            written.append(f"заряд из сети в зоне {n} {word}")
        if written:
            summary.append(f"• Записал: {'; '.join(written)}")
        if writes.deferred:
            summary.append(deferred_line(writes.deferred, facts.scheduled))
        summary.extend(held_lines(writes.held_commands))
        if writes.apply_errors:
            summary.append(f"• ⚠️ Не удалось записать: {', '.join(writes.apply_errors)}")
    else:
        if facts.optimizer_plan is not None and not facts.optimizer_plan["floor_relaxed"]:
            changes = [
                (t["n"], round(t["optimal_soc_pct"]))
                for t in facts.optimizer_plan["zone_targets"]
                if t.get("optimal_soc_pct") is not None
                and abs(t["optimal_soc_pct"] - t["soc_pct"]) >= facts.caps.soc_step_pct
            ]
        else:
            changes = [(p["n"], round(p["recommended_soc_pct"])) for p in inverter.would_raise]
        if changes:
            summary.append(f"• Предлагаю зоны: {compact_zones(changes, zone_starts)}")
        else:
            summary.append("• Зоны в инверторе менять не нужно")
    summary += forecast_lines(
        calendar_day_totals(
            facts.starts_plan,
            facts.tz,
            forecast.load_prediction["load_p50_kw"].to_numpy()[:PLAN_HOURS],
            forecast.pv_p50[:PLAN_HOURS] if forecast.pv_day is not None else None,
        )
    )
    if facts.optimizer_plan is not None:
        savings = facts.optimizer_plan.get("savings_day1")
        if savings is None:
            savings = facts.optimizer_plan.get("savings")
        if savings is not None:
            summary.append(savings_line(savings, bool(facts.optimizer_plan.get("tariff_enabled"))))
        if facts.optimizer_plan["grid_charge_kwh_cheap"] >= 0.3:
            summary.append(
                "• Ночью зарядит из сети по дешёвому тарифу "
                f"≈{_ru(facts.optimizer_plan['grid_charge_kwh_cheap'])} кВт·ч"
            )
        if facts.optimizer_plan["floor_relaxed"]:
            summary.append(
                "• ⚠️ Почасовой запас заряда по прогнозу не выдержать — "
                "план с одним минимумом на все часы"
            )
    elif facts.optimizer_error:
        summary.append(
            "• ⚠️ Оптимизатор завершился ошибкой — зоны посчитаны по простому правилу "
            f"({facts.optimizer_error[:120]})"
        )
    elif facts.opts.get("optimizer_enabled", True):
        summary.append("• ⚠️ Оптимизатор не нашёл решения — зоны посчитаны по простому правилу")
    if forecast.self_learning_error:
        summary.append(
            "• ⚠️ Самокоррекция прогнозов не сработала — прогнозы без поправки "
            f"({forecast.self_learning_error[:120]})"
        )
    if reserve.reserve_shortfall_kwh > 0.05:
        summary.append(
            "• ⚠️ Запас на отключение сети не помещается в батарею: "
            f"не хватает ≈{_ru(reserve.reserve_shortfall_kwh)} кВт·ч"
        )
    if inverter.floor_warning:
        summary.append(f"• ⚠️ {inverter.floor_warning[0].upper()}{inverter.floor_warning[1:]}")
    for note in inverter.inverter_notes:
        summary.append(f"• ⚠️ {note[0].upper()}{note[1:]} — в инвертор ничего не записано")
    summary += [
        line
        for line in (
            _inverter_set_line(facts.inverter_set_refresh),
            _pv_capacity_note(facts.audit, facts.configured, facts.issue),
        )
        if line is not None
    ]
    if facts.entity_note is not None:
        summary.append(facts.entity_note)
    if forecast.weather_stale and forecast.weather_name is not None:
        summary.append("• ⚠️ Нет интернета — погода взята из последнего сохранённого прогноза")
    if bms.calib.get("window_local"):
        summary.append(f"• Калибровка батареи: зарядит до 100% в {bms.calib['window_local']}")
    elif bms.calib.get("no_zone"):
        summary.append(
            "• Калибровка батареи отложена: ни одна зона инвертора не лежит целиком "
            "в ночном окне заряда — сдвиньте границы зон к началу и концу дешёвого тарифа"
        )
    summary += [_deferrable_line(item) for item in facts.flexible if item.get("start_local")]
    return summary


def _build_report(facts: RunFacts, lines: list[str], summary: list[str]) -> dict:
    """The run's report (saved, read by the panel and the sensors)."""
    forecast = facts.forecast
    reserve = facts.reserve
    inverter = facts.inverter
    bms = facts.bms
    writes = facts.writes
    held_zones = sorted({c["n"] for c in writes.held_commands if c["kind"] != "flag"})
    ample_zones = sorted({c["n"] for c in writes.held_commands if c["kind"] == "ample"})
    report = {
        "issue_utc": facts.issue.isoformat(),
        "site": facts.site,
        "apply_mode": facts.apply_mode,
        "apply_deferred": {"count": writes.deferred},
        "inverter_writes": write_counts(_write_state(), datetime.now(UTC), facts.tz),
        "data": {
            **({"inverter_set_refresh": facts.inverter_set_refresh} if facts.inverter_set_refresh is not None else {}),
            "audit_rows_appended": facts.appended,
            "audit_through": facts.audit.index[-1].isoformat(),
            "grid_transitions_recorded": facts.new_transitions,
            "weather_archive": forecast.weather_name,
            "weather_model": forecast.model,
            **({"weather_comparison": forecast.comparison} if forecast.comparison else {}),
            **({"pv_sources": forecast.candidates["source_summary"]} if "source_summary" in forecast.candidates else {}),
            "weather_stale": forecast.weather_stale,
            "models_learning": forecast.models_learning,
            "load_method": forecast.load_method,
            "pv_method": forecast.pv_method,
            "load_fallback_reason": forecast.load_fallback_reason,
            **({"pv_fallback_reason": forecast.pv_fallback_reason} if forecast.pv_fallback_reason else {}),
            "optimizer_error": facts.optimizer_error,
            "inverter_state_fallback": inverter.inverter_notes,
            "topology": facts.ent["topology"],
            **({"battery_layout": "separate", "capacity_kwh": facts.opts["capacity_kwh"]}
               if facts.ent.get("banks") else {}),
            "inverters": inverter_report(facts.opts, facts.ent, inverter.inverter_notes, inverter.master_notes),
            "pv_arrays": pv_arrays_report(facts.opts, facts.issue),
            "self_learning_error": forecast.self_learning_error,
            "battery_soh": round(reserve.soh, 4),
            "battery_soh_source": reserve.soh_source,
            # The overview also needs these when there is no optimizer replay.
            "battery_limits": {
                "capacity_kwh": float(facts.opts["capacity_kwh"]) * reserve.soh,
                "min_soc_pct": optimize.soc_bounds(facts.opts)[0] * 100,
                "max_discharge_kw": float(facts.opts["max_discharge_kw"]),
                "discharge_efficiency": reserve.settings.discharge_efficiency,
            },
            "entity_checks": facts.entity_checks,
            "plan_horizon_hours": PLAN_HOURS,
            "whole_house_backup": learning.whole_house_on_backup(facts.audit),
            "calibration": bms.calib,
            "priority_mode": str(facts.opts.get("priority_mode", policy.DEFAULT_PRIORITY)),
            "reserve_margin_hours": reserve.margin_hours,
            "tuning": reserve.tuning,
            "reserve_pv_aware": bool(facts.opts.get("reserve_pv_aware", True)),
            "hardware": {
                "learned": facts.learned_hardware,
                "autotune": bool(facts.opts.get("autotune", False)),
                "applied": facts.autotune_notes,
                "applied_en": facts.autotune_notes_en,
            },
            "self_learning": {
                "load": forecast.calibrations["load"].to_dict() if "load" in forecast.calibrations else None,
                "drift": forecast.drift or None,
                "pv_nowcast": forecast.pv_nowcast,
                "pv_checks": forecast.pv_checks or None,
                "pv_ensemble": forecast.pv_ensemble,
                "pv_solcast": forecast.pv_solcast,
            },
            "snow": dict(
                forecast.snow_state or {},
                covered=snow.covered(forecast.snow_state),
                applied=forecast.snow_applied,
                closed_hours=int(forecast.snow_closed.sum()),
                reduced_hours=int((forecast.snow_left < 1.0).sum()),
                loss_pct=forecast.snow_loss_pct,
                error=forecast.snow_error,
            ),
        },
        "weather_hour": weather_hour(forecast.weather, facts.issue),
        "day_ahead_hour": _day_ahead_hour(facts.issue),
        "hourly": {
            "starts_utc": [s.isoformat() for s in facts.starts],
            "load_p10_kw": [round(float(forecast.load_prediction["load_p10_kw"].iloc[i]), 4) for i in range(HORIZON_HOURS)],
            "load_p50_kw": [round(float(forecast.load_prediction["load_p50_kw"].iloc[i]), 4) for i in range(HORIZON_HOURS)],
            "load_p90_kw": [round(float(forecast.load_prediction["load_p90_kw"].iloc[i]), 4) for i in range(HORIZON_HOURS)],
            "pv_p10_kw": [round(v, 4) for v in forecast.pv_p10[:HORIZON_HOURS]],
            "pv_p50_kw": [round(v, 4) for v in forecast.pv_p50[:HORIZON_HOURS]],
            "pv_p90_kw": [round(v, 4) for v in forecast.pv_p90[:HORIZON_HOURS]],
        },
        "load_forecast_kwh_24h": facts.load_day,
        "pv_forecast_kwh_24h": forecast.pv_day,
        "load_forecast_kwh_day2": facts.load_day2,
        "pv_forecast_kwh_day2": forecast.pv_day2,
        "reserve": {
            "reserve_kwh": round(reserve.plan.reserve_kwh, 3),
            "floor_soc": round(reserve.plan.floor_soc, 4),
            "critical_load_kw": round(reserve.plan.critical_load_kw, 3),
            "duration_hours": round(reserve.plan.duration_hours, 2),
            "hold_until_local": facts.hold_until,
            "regime": reserve.regime,
            "margin_hours": reserve.margin_hours,
            "shortfall_reserve_kwh": round(reserve.reserve_shortfall_kwh, 3),
            "shortfall_kwh": round(reserve.plan.shortfall_kwh, 3),
            "soh": round(reserve.soh, 4),
        },
        "advisory": {
            "recommended_floor_soc": reserve.recommended_floor,
            "exact_floor_soc": round(reserve.profile.steps[0].floor_soc, 4),
            "floor_profile": [
                {
                    "start_local": reserve.profile.steps[i].start.astimezone(facts.tz).strftime("%H:%M"),
                    "floor_soc": reserve.floors[i],
                    "crossover_local": (
                        reserve.profile.steps[i].crossover.astimezone(facts.tz).strftime("%H:%M")
                        if reserve.profile.steps[i].crossover
                        else None
                    ),
                }
                for i in range(HORIZON_HOURS)
            ],
            "max_floor_soc": facts.caps.ceil_soc(reserve.profile.max_floor_soc),
            "energy_to_crossover_kwh": round(reserve.profile.steps[0].stored_kwh, 3),
            "crossover_utc": (
                reserve.profile.steps[0].crossover.isoformat() if reserve.profile.steps[0].crossover else None
            ),
            "current_floor_soc": inverter.current_floor,
            "delta_pp": facts.delta_pp,
            "programs": inverter.programs,
            **(
                {
                    "programs_by_inverter": {
                        facts.ent["inverters"][i]["name"]: p for i, p in inverter.programs_by_inverter.items()
                    }
                }
                if inverter.programs_by_inverter
                else {}
            ),
            "would_raise_zones": inverter.would_raise,
            "deferrable": facts.flexible,
            "grid_charge": facts.grid_charge,
            "autonomy_hours": None if facts.autonomy_hours is None else round(facts.autonomy_hours, 2),
            "outage_now": facts.outage_now,
            "off_grid_since_utc": reserve.off_grid.start.isoformat() if reserve.off_grid else None,
            "writes_paused": "grid_down" if facts.apply_mode and reserve.grid_down else None,
            "optimizer": facts.optimizer_plan,
            **({"held_commands": writes.held_commands} if writes.held_commands else {}),
            **({"held_zones": held_zones} if held_zones else {}),
            **({"ample_zones": ample_zones} if ample_zones else {}),
            "applied": writes.applied,
            "apply_errors": writes.apply_errors,
        },
        "outage_risk": (
            {
                "hourly_probability": [round(p, 4) for p in reserve.risk.hourly_probability],
                "risk_hours": [h for h in range(24) if reserve.risk.risk_hours[h]],
                "risk_windows": reserve.risk_windows,
                "mean_duration_hours": round(reserve.risk.mean_duration_hours, 2),
                "duration_p90_hours": round(reserve.risk.duration_p90_hours, 2),
                "days_observed": round(reserve.risk.days_observed, 1),
                "outages_count": reserve.risk.outages_count,
            }
            if reserve.risk is not None
            else None
        ),
        "outage_stats": reserve.stats,
        "battery_now_pct": inverter.battery_now,
        "notification": "\n".join(lines),
        "summary": "\n".join(summary),
    }
    if facts.optimizer_plan and not facts.optimizer_plan.get("floor_relaxed"):
        keys = ("time_zone", "min_soc_pct", "max_soc_pct", "charge_efficiency", "discharge_efficiency",
                "max_charge_kw", "max_discharge_kw", "tariff_enabled", "tariff_cheap_windows",
                "tariff_normal_price", "tariff_cheap_price")
        report["replay"] = {
            "options": {**{k: facts.opts[k] for k in keys},
                        "capacity_kwh": float(facts.opts["capacity_kwh"]) * reserve.soh},
            "floors": bms.floors_plan,
            "pv_day2": forecast.pv_p50[HORIZON_HOURS:],
            "load_day2": forecast.load_prediction["load_p50_kw"].iloc[HORIZON_HOURS:].tolist(),
        }
    return report


def _save_and_notify(facts: RunFacts, report: dict, metrics_scored, notify: str) -> None:
    """Save the report, publish the sensors, send the plan notification and
    raise or clear the problem notifications."""
    forecast = facts.forecast
    writes = facts.writes
    out_dir = DATA / "shadow_reports"
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / f"{facts.issue.astimezone(facts.tz):%Y-%m-%d}.json"
    data_store.write_json(out_path, report)

    report["data"]["metrics_scored_days"] = metrics_scored

    published: list[str] = []
    if facts.opts.get("publish_sensors", False):
        published = publish_sensors(report, facts.flexible, facts.tz)
    report["data"]["published_sensors"] = published

    if facts.opts.get("notifications", True) and (notify == "always" or writes.applied or writes.apply_errors):
        ha_service(
            "persistent_notification",
            "create",
            {
                "title": f"Solar Reserve — план батареи, {facts.issue.astimezone(facts.tz):%d.%m}",
                "message": report["summary"],
                "notification_id": "emhass_shadow_plan",
            },
        )

    # Error notifications: stable ids, self-clearing on recovery. Unlike the
    # plan summary these fire on every run, including quiet hourly replans.
    if forecast.weather_stale:
        if forecast.weather_name is not None:
            notify_problem(
                "weather",
                "Solar Reserve: прогноз погоды устарел",
                "Нет связи с Open-Meteo — солнечный прогноз посчитан по архивному "
                f"снапшоту {forecast.weather_name} и может расходиться с реальной погодой. "
                "Проверь интернет и маршрут на хосте. Уведомление исчезнет само, "
                "когда свежий прогноз скачается.",
            )
        else:
            notify_problem(
                "weather",
                "Solar Reserve: нет прогноза погоды",
                "Нет связи с Open-Meteo и нет ни одного архивного снапшота — "
                "солнечный прогноз принят нулевым, план консервативный. "
                "Проверь интернет и маршрут на хосте.",
            )
    else:
        notify_problem("weather", "", None)
    if facts.entity_note is not None:
        notify_problem(
            "entities",
            "Solar Reserve: проблемы с сущностями",
            facts.entity_note.lstrip("• ")
            + " Панель → «Проверка и настройка сущностей» подскажет, что именно не так.",
        )
    else:
        notify_problem("entities", "", None)


def run(
    notify: str = "always", inverter_set_refresh: dict | None = None, scheduled: bool = True,
    preview: bool = False,
) -> dict:
    """One planning run; notify "changes" sends the notification only when
    the run wrote to the inverter or hit a write error. inverter_set_refresh
    is this run's history rebuild (or its error), reported only when given.
    scheduled is False for a run an event started: it writes only the outage
    reserve (and a calibration charge), the rest waits for a scheduled run.
    A tilt preview only refreshes the panel. It never issues a plan."""
    snapshot_states()
    configured = options()
    learned_hardware = hardware.load(DATA)
    # autotune: learned capacity/efficiency/limits/geometry replace the
    # configured ones (in this run's copy only); otherwise opts == configured.
    opts, autotune_notes, autotune_notes_en = hardware.effective_options(
        configured, learned_hardware
    )
    ent = resolve_entities(opts)
    if ent["banks"]:
        opts = dict(opts, capacity_kwh=sum(ent["banks"].values()))
    entity_checks = validate_entities()
    site = {
        "latitude": opts["latitude"],
        "longitude": opts["longitude"],
        "time_zone": opts["time_zone"],
        "open_meteo_model": weather_models.selected(opts),
    }
    tz = ZoneInfo(site["time_zone"])

    if not preview:
        recheck_writes(datetime.now(UTC), tz)
    audit, appended = update_audit(
        dict(site, max_charge_kw=opts.get("max_charge_kw")),
        ent,
        backfill_days=float(opts.get("history_backfill_days", 14)),
    )
    # Rows of a site without an export counter written before 0.34.0: read as
    # the retrain reads them, or the nowcast, the stage checks and the Solcast
    # blend would have no measured PV for hours the model was trained on.
    audit = assume_no_export(audit, ent, opts.get("max_charge_kw"))
    audit.attrs["backup_layout"] = opts.get("backup_layout", "auto")
    new_transitions = update_outage_log(ent)

    issue = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    starts = pd.date_range(issue, periods=HORIZON_HOURS, freq="h")
    starts_plan = pd.date_range(issue, periods=PLAN_HOURS, freq="h")

    audit, forecast = _forecast(opts, ent, site, tz, audit, issue, starts_plan)
    caps = adapter.caps(opts)
    reserve = _outage_reserve(
        opts, site, tz, audit, issue, starts_plan, learned_hardware, caps, forecast,
        _entity_state(ent["grid_binary"]),
    )
    inverter = _inverter_view(opts, ent, audit, issue, starts, tz, caps, reserve)
    bms = _bms_calibration(opts, audit, issue, starts, tz, reserve, inverter)
    optimizer_plan, optimizer_error = _optimize(opts, starts_plan, forecast, reserve, inverter, bms)
    if not preview:
        _log_forecast(issue, starts_plan, forecast, reserve)
    flexible, autonomy_hours, outage_now = _outlook(
        opts, starts, tz, forecast, reserve, inverter, optimizer_plan
    )
    grid_charge = _grid_charge_flags(
        opts, ent, caps, starts, tz, forecast, reserve, inverter, bms, optimizer_plan
    )
    if opts.get("apply_mode", False) and not _apply_mode_still_on():
        # Switched off while this run was computing: the off switch acts now,
        # and the report says "shadow" like any run with apply mode off.
        opts = {**opts, "apply_mode": False}
    writes = Writes([], [], [], [], 0, []) if preview else _apply(
        opts, ent, caps, issue, starts, tz, reserve, inverter, bms, optimizer_plan,
        grid_charge, scheduled, [float(v) for v in forecast.load_prediction["load_p90_kw"]],
    )

    metrics_scored = update_metrics(
        audit, tz, dict(opts, capacity_kwh=float(opts["capacity_kwh"]) * reserve.soh)
    )
    facts = RunFacts(
        configured=configured,
        learned_hardware=learned_hardware,
        opts=opts,
        autotune_notes=autotune_notes,
        autotune_notes_en=autotune_notes_en,
        ent=ent,
        entity_checks=entity_checks,
        site=site,
        tz=tz,
        audit=audit,
        appended=appended,
        new_transitions=new_transitions,
        issue=issue,
        starts=starts,
        starts_plan=starts_plan,
        caps=caps,
        optimizer_plan=optimizer_plan,
        optimizer_error=optimizer_error,
        flexible=flexible,
        autonomy_hours=autonomy_hours,
        outage_now=outage_now,
        grid_charge=grid_charge,
        scheduled=scheduled,
        inverter_set_refresh=inverter_set_refresh,
        hold_until=_series_hold_until(reserve.regime, tz),
        load_day=_load_kwh(forecast.load_prediction, slice(None, HORIZON_HOURS)),
        load_day2=_load_kwh(forecast.load_prediction, slice(HORIZON_HOURS, None)),
        delta_pp=round((reserve.recommended_floor - inverter.current_floor) * 100),
        entity_note=_entity_issue_note(entity_checks),
        apply_mode=bool(opts.get("apply_mode", False)),
        forecast=forecast,
        reserve=reserve,
        inverter=inverter,
        bms=bms,
        writes=writes,
    )
    report = _build_report(facts, _detail_lines(facts), _summary_lines(facts))
    if not preview:
        _save_and_notify(facts, report, metrics_scored, notify)
    drop_states()
    return report
