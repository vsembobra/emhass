"""Explicit discovery previews for one inverter at a time.

ha-solarman (github.com/davidrapan/ha-solarman) builds entities
from fixed profiles, so a role is found by its profile item, not by entity
id: every entity's registry unique_id is "<config entry id>_<item key>",
the key slugified from the item's name and platform ("Battery Power"
sensor -> "battery_power_sensor"). It survives a renamed device or entity.
The same integration exposes the inverter's own settings, which give the
battery capacity (Ah x nominal voltage) and the limits: grid charging and
battery discharging current x voltage, capped by the rated power (the
grid-charge current is what bounds the planned night charge). The Home Assistant
core config gives the site location and time zone.

Reading options never searches Home Assistant or applies a discovery cache.
The search button previews candidates; the owner explicitly saves a choice.
"""

from __future__ import annotations

import json
import math
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import data_store
import options_meta
import pv_periods
import pv_source
import settings_lists
import tilt

DISCOVERY_FILE = "discovery.json"
VERSION = 1
REFRESH_EVERY = timedelta(hours=6)
NONE = "none"
SOLARMAN = "ha-solarman"
CORE = "Home Assistant"
REQUIRED_KEYS = ("entity_load_power", "entity_critical_load_power", "entity_pv_power", "entity_battery_soc", "entity_grid_status")

LV_NOMINAL_V = 51.2  # 16-cell LiFePO4: the usual low-voltage Deye pack
LEAD_NOMINAL_V = 48.0
HV_MIN_V = 60.0  # a high-voltage pack: its measured voltage is the nominal one
MAX_ZONES = 12

# option -> profile item keys, first found wins
ENTITY_ITEMS = {
    "entity_load_power": ("load_power_sensor", "house_load_power_sensor"),
    "entity_critical_load_power": (
        "load_ups_power_sensor", "backup_load_power_sensor", "load_power_sensor", "house_load_power_sensor",
    ),
    "entity_pv_power": ("pv_power_sensor",),
    "entity_pv_counter": ("total_production_sensor", "today_production_sensor"),
    "entity_battery_power": ("battery_power_sensor",),
    "entity_grid_power": ("grid_power_sensor",),
    "entity_battery_soc": ("battery_sensor",),
    "entity_grid_status": ("grid_binary_sensor",),
    "entity_grid_voltage": ("grid_l1_voltage_sensor", "grid_voltage_sensor"),
    "entity_export_counter": ("total_energy_export_sensor",),
    "entity_battery_soh": ("battery_soh_sensor",),
}
ZONE_ITEMS = {
    "tou_soc_entity_template": "program_{n}_soc_number",
    "tou_time_entity_template": "program_{n}_time_time",
    "tou_grid_charge_entity_template": "program_{n}_charging_select",
}
SETTING_ITEMS = {
    "capacity_ah": "battery_capacity_number",
    "battery_v": "battery_voltage_sensor",
    "charge_a": "battery_grid_charging_current_number",
    "discharge_a": "battery_max_discharging_current_number",
    "control_mode": "battery_control_mode_select",
    "device": "device_sensor",
}
LOCATION_KEYS = ("latitude", "longitude", "time_zone")
HA_LOCATION_FILE = "ha_location.json"  # Home Assistant's location, kept for the runs
AUTO_KEYS = (
    *ENTITY_ITEMS,
    "ct_power_pairs",
    *ZONE_ITEMS,
    "tou_zones",
    "capacity_kwh",
    "max_charge_kw",
    "max_discharge_kw",
    *LOCATION_KEYS,
)


def _slug(text) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")


def _item_key(entry: dict) -> str | None:
    """Profile item key of one registry entry ("battery_power_sensor")."""
    unique = str(entry.get("unique_id") or "").lower()
    prefix = _slug(entry.get("config_entry_id") or "")
    if prefix and unique.startswith(prefix + "_"):
        return unique[len(prefix) + 1 :]
    name = entry.get("original_name")
    if name:  # older unique_id formats: the item name and the platform
        return _slug(f"{name}_{str(entry.get('entity_id', '')).split('.', 1)[0]}")
    return None


def _template(entity_ids: list[str | None]) -> str | None:
    """One {n} template that yields every zone's entity, or None."""
    if not entity_ids or None in entity_ids:
        return None
    first = entity_ids[0]
    for at in (m.start() for m in re.finditer("1", first)):
        candidate = first[:at] + "{n}" + first[at + 1 :]
        if all(candidate.format(n=n) == e for n, e in enumerate(entity_ids, start=1)):
            return candidate
    return None


def _number(states: dict, entity: str | None, attribute: str | None = None) -> float | None:
    state = states.get(entity) if entity else None
    if not state:
        return None
    raw = (state.get("attributes") or {}).get(attribute) if attribute else state.get("state")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value > 0 else None


def _battery_settings(items: dict, states: dict) -> dict:
    def number(name, attribute=None):
        return _number(states, items.get(SETTING_ITEMS[name]), attribute)

    measured = number("battery_v")
    mode = str((states.get(items.get(SETTING_ITEMS["control_mode"], "")) or {}).get("state", ""))
    if measured is not None and measured > HV_MIN_V:
        volts = measured
    elif mode.lower().startswith("lead"):
        volts = LEAD_NOMINAL_V
    else:
        volts = LV_NOMINAL_V
    found = {}
    amp_hours = number("capacity_ah")
    if amp_hours and 1.0 <= amp_hours * volts / 1000.0 <= 200.0:
        found["capacity_kwh"] = round(amp_hours * volts / 1000.0, 1)
    rated = number("device", "Rated Power")  # W, an attribute of the Device sensor
    rated_kw = rated / 1000.0 if rated else math.inf
    for option, name in (("max_charge_kw", "charge_a"), ("max_discharge_kw", "discharge_a")):
        amps = number(name)
        if amps:
            kw = min(amps * volts / 1000.0, rated_kw)
            if 0.5 <= kw <= 50.0:
                found[option] = round(kw, 1)
    return found


def _location(core: dict | None) -> dict:
    if not core:
        return {}
    found = {}
    for key in ("latitude", "longitude"):
        try:
            value = float(core.get(key))
        except (TypeError, ValueError):
            continue
        if math.isfinite(value) and value != 0.0:
            found[key] = value
    if str(core.get("time_zone") or "").strip():
        found["time_zone"] = str(core["time_zone"]).strip()
    return found


def _ct_power_pairs(entries: list[tuple[str, dict]], items: dict, states: dict) -> str:
    """Only pair signed active power channels from this device. Never sum a partial set."""
    channels = {}
    phases = 0
    for key, row in entries:
        phase = re.fullmatch(r"(?:load(?:_ups)?|grid|output)_l([1-3])_(?:power|voltage)_sensor", key)
        if phase:
            phases = max(phases, int(phase[1]))
        ct = re.fullmatch(r"(external|internal)_ct_?([1-9]?)(?:_active)?_power_sensor", key)
        if not ct and not re.fullmatch(r"grid_l[12]_power_sensor", key):
            continue
        if ct:
            phases = max(phases, int(ct[2] or 1))
            key = f"{ct[1]}{ct[2] or 1}"
        # Even a disabled CT indicates the phase exists. Never downgrade a
        # three-phase installation to two because the last pair is missing.
        if row.get("disabled_by"):
            continue
        if key in channels:
            return ""
        channels[key] = row["entity_id"]
    if "external1" not in channels or phases > 3:
        return ""

    device = states.get(items.get("device_sensor")) or {}
    model = _slug(device.get("state", ""))
    attrs = device.get("attributes") or {}
    if "3_phase" in model or "three_phase" in model:
        phases = 3
    elif model != "single_phase_hybrid_inverter":
        # The single-phase profile can publish a default of 3 for this attribute.
        count = str(attrs.get("Device Phases") or attrs.get("Phases") or "")
        if count in ("2", "3"):
            phases = max(phases, int(count))
    # ha-solarman deye_hybrid exposes internal registers 0xA7/0xA8
    # as Grid L1/L2 Power. Grid Power (0xA9) is a different measurement.
    deye_grid_port = (
        phases <= 2 and model == "single_phase_hybrid_inverter"
        and "external_power_sensor" in items and "output_l1_power_sensor" in items
        and not any(k.startswith("internal") for k in channels)
    )
    pairs = []
    for n in range(1, phases + 1):
        external = channels.get(f"external{n}")
        internal = channels.get(f"grid_l{n}_power_sensor" if deye_grid_port else f"internal{n}")
        for entity in (external, internal):
            attrs = (states.get(entity) or {}).get("attributes") or {}
            if not entity or attrs.get("unit_of_measurement") != "W" or attrs.get("device_class") not in (None, "power"):
                return ""
        pairs.append(f"{external} {internal}")
    text = ", ".join(pairs)
    try:
        settings_lists.ct_pairs(text)
    except ValueError:
        return ""
    return text


def _discover_one(
    registry: list[dict], states: dict[str, dict], core: dict | None, now: datetime | None = None
) -> dict:
    """What the options can take from HA: {"found": {option: value}, "source": {option: label}}."""
    entries = []
    items = {}
    for entry in registry:
        if not isinstance(entry, dict) or entry.get("platform") != "solarman" or not entry.get("entity_id"):
            continue
        key = _item_key(entry)
        if key:
            entries.append((key, entry))
            if not entry.get("disabled_by"):
                items[key] = entry["entity_id"]
    found: dict = {}
    for option, keys in ENTITY_ITEMS.items():
        entity = next((items[k] for k in keys if k in items), None)
        if entity:
            found[option] = entity
    pairs = _ct_power_pairs(entries, items, states)
    if pairs:
        found["ct_power_pairs"] = pairs
    zones = 0
    while zones < MAX_ZONES and all(
        pattern.format(n=zones + 1) in items
        for pattern in (
            ZONE_ITEMS["tou_soc_entity_template"],
            ZONE_ITEMS["tou_time_entity_template"],
        )
    ):
        zones += 1
    if zones:
        found["tou_zones"] = zones
        for option, pattern in ZONE_ITEMS.items():
            template = _template([items.get(pattern.format(n=n)) for n in range(1, zones + 1)])
            if template:
                found[option] = template
    found.update(_battery_settings(items, states))
    location = _location(core)
    source = dict.fromkeys(found, SOLARMAN)
    source.update(dict.fromkeys(location, CORE))
    found.update(location)
    return {
        "version": VERSION,
        "checked_utc": (now or datetime.now(UTC)).isoformat(),
        "solarman_entities": len(items),
        "ct_incomplete": not pairs and any(k.startswith("external_ct") and k.endswith("_power_sensor") for k, _ in entries),
        "found": found,
        "source": source,
    }


def discover(
    registry, states: dict, core: dict | None, now: datetime | None = None, devices=None
) -> dict:
    """Preview coherent inverter candidates; several devices require a choice."""
    device_names = {}
    for device in devices if isinstance(devices, list) else []:
        if isinstance(device, dict) and device.get("id"):
            name = str(device.get("name_by_user") or device.get("name") or "").strip()
            if name:
                device_names[str(device["id"])] = name
    groups: dict[tuple[str, str], list[dict]] = {}
    for entry in registry:
        if not isinstance(entry, dict) or entry.get("platform") != "solarman":
            continue
        config_id = str(entry.get("config_entry_id") or "")
        device_id = str(entry.get("device_id") or config_id)
        if config_id and entry.get("entity_id"):
            groups.setdefault((config_id, device_id), []).append(entry)
    candidates = []
    for (config_id, device_id), entries in groups.items():
        result = _discover_one(entries, states, core, now)
        if "entity_battery_soc" not in result["found"]:
            continue
        replacement = candidate_options(result["found"])
        soc = result["found"].get("entity_battery_soc", "")
        label = (
            device_names.get(device_id)
            or ((states.get(soc) or {}).get("attributes") or {}).get("friendly_name")
            or soc
        )
        candidates.append({
            "id": f"{config_id}:{device_id}", "device_id": device_id,
            "label": str(label), "soc_value": _soc_value(states, soc), **result,
            "options": replacement,
            "labels": {key: {
                "label": options_meta.OPTION_META[key]["label"],
                "label_en": options_meta.OPTION_META[key]["label_en"],
            } for key in replacement if key in options_meta.OPTION_META},
        })
    # Never merge or arbitrarily choose among two battery inverters.
    result = _discover_one([], states, core, now)
    if len(candidates) == 1:
        result.update({k: candidates[0][k] for k in ("found", "source", "solarman_entities")})
    result["candidates"] = candidates
    if len(candidates) >= 2:
        result["shared_battery"] = shared_battery_hint(candidates, states)
    return result


def candidate_options(found: dict) -> dict:
    """Replace device bindings as a set, including clearing undiscovered ones.

    Keeping an old TOU/floor binding while switching SOC/load to another
    inverter would steer the wrong device. Non-device settings stay intact.
    """
    return {**dict.fromkeys((*ENTITY_ITEMS, *ZONE_ITEMS, "floor_input_entity", "ct_power_pairs"), ""), **found}


SOC_SHARED_PP = 3.0
MASTER_NAME = "Инвертор 1"
EXTRA_KEYS = (
    "entity_load_power", "entity_critical_load_power", "entity_pv_power",
    "entity_battery_power", "entity_grid_power", "entity_export_counter", "entity_pv_counter",
    "entity_battery_soc", "tou_soc_entity_template", "tou_time_entity_template",
    "tou_grid_charge_entity_template",
)


def _soc_value(states: dict, entity) -> float | None:
    try:
        value = float((states.get(entity) or {}).get("state"))
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def shared_battery_hint(candidates: list[dict], states: dict) -> dict:
    """Whether the candidates look like one battery: close SOC, equal known capacity.

    When they do not, "reason" says why: soc_missing (a SOC unreadable),
    soc_differs or capacity_differs.
    """
    soc = {}
    for candidate in candidates:
        entity = candidate["found"].get("entity_battery_soc")
        try:
            value = float((states.get(entity) or {}).get("state"))
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            soc[candidate["id"]] = value
    capacities = {c["found"]["capacity_kwh"] for c in candidates if c["found"].get("capacity_kwh")}
    if not candidates:
        return {"shared": False, "soc": soc}
    if len(soc) < len(candidates):
        return {"shared": False, "soc": soc, "reason": "soc_missing"}
    if max(soc.values()) - min(soc.values()) > SOC_SHARED_PP:
        return {"shared": False, "soc": soc, "reason": "soc_differs"}
    if len(capacities) > 1:
        return {"shared": False, "soc": soc, "reason": "capacity_differs"}
    return {"shared": True, "soc": soc}


def _default_master(candidates: list[dict]) -> dict:
    return next(
        (c for c in candidates if c["found"].get("tou_soc_entity_template")), candidates[0]
    )


def _resolve_master(candidates: list[dict], master_id: str | None) -> dict:
    if not candidates:
        raise ValueError("No inverter selected")
    master = (
        next((c for c in candidates if c["id"] == master_id), None)
        if master_id
        else _default_master(candidates)
    )
    if master is None:
        raise ValueError("The master inverter is not among the selected ones")
    return master


def _entity(value) -> str:
    return str(value or "").strip().lower()


def _match_extras(others: list[dict], stored_extras: list | None) -> list[dict | None]:
    """The stored extra each candidate is the same inverter as, or None.

    Same inverter = the same battery SOC entity, else the same load power
    entity (entity ids compared without case or surrounding spaces).
    """
    stored = [e for e in stored_extras or [] if isinstance(e, dict)]
    taken: set[int] = set()
    matches: list[dict | None] = [None] * len(others)
    for key in ("entity_battery_soc", "entity_load_power"):
        for index, candidate in enumerate(others):
            entity = _entity(candidate["found"].get(key))
            if matches[index] is not None or not entity:
                continue
            for position, extra in enumerate(stored):
                same = _entity(extra.get(key)) == entity
                if position not in taken and same:
                    # a stored extra that names another SOC is another inverter
                    other_soc = _entity(extra.get("entity_battery_soc"))
                    if key == "entity_load_power" and other_soc:
                        continue
                    taken.add(position)
                    matches[index] = extra
                    break
    return matches


def removed_extras(
    candidates: list[dict], master_id: str | None, stored_extras: list | None, lang: str = "ru"
) -> list[str]:
    """Names of the stored extras that no selected inverter is the same one as.

    The master counts too: an extra chosen as the new master stays in the
    set. An extra without a name is called by its default name ("Inverter N",
    in the panel language).
    """
    master = _resolve_master(candidates, master_id)
    others = [c for c in candidates if c is not master]
    matched = _match_extras([master, *others], stored_extras)
    kept = {id(extra) for extra in matched if extra is not None}
    base = "Инвертор" if lang != "en" else "Inverter"
    stored = [e for e in stored_extras or [] if isinstance(e, dict)]
    return [
        str(e.get("name") or "").strip() or f"{base} {position + 2}"  # the master is inverter 1
        for position, e in enumerate(stored)
        if id(e) not in kept
    ]


def flags_not_everywhere(candidates: list[dict]) -> bool:
    """The grid-charge flag template was found on some inverters but not all."""
    found = {bool(c["found"].get("tou_grid_charge_entity_template")) for c in candidates}
    return len(found) > 1


def set_options(
    candidates: list[dict],
    master_id: str | None,
    topology: str,
    stored_extras: list | None = None,
    lang: str = "ru",
) -> dict:
    """Options for several inverters on one battery: the master plus extra_inverters."""
    master = _resolve_master(candidates, master_id)
    options = candidate_options(master["found"])
    others = [c for c in candidates if c is not master]
    if not others:
        return {**options, "inverter_topology": "single", "extra_inverters": []}
    # One site's CT field cannot describe separate measurement boundaries.
    options["ct_power_pairs"] = ""
    matches = _match_extras(others, stored_extras)
    used = {MASTER_NAME} | {str(m.get("name") or "") for m in matches if m is not None}
    base = "Инвертор" if lang != "en" else "Inverter"
    extras = []
    for position, (candidate, match) in enumerate(zip(others, matches, strict=True)):
        if match is not None and str(match.get("name") or "").strip():
            name = str(match["name"])
        else:
            number = position + 2  # the master is inverter 1
            while f"{base} {number}" in used:
                number += 1
            name = f"{base} {number}"
            used.add(name)
        extras.append({"name": name, **{k: str(candidate["found"].get(k) or "") for k in EXTRA_KEYS}})
    for key in ("max_charge_kw", "max_discharge_kw"):
        values = [c["found"].get(key) for c in candidates]
        if all(values):
            options[key] = round(sum(values), 1)
    if topology == "independent" and flags_not_everywhere(candidates):
        # check_topology wants the flag on every inverter or on none.
        options["tou_grid_charge_entity_template"] = NONE
        for extra in extras:
            extra["tou_grid_charge_entity_template"] = ""
    return {**options, "inverter_topology": topology, "extra_inverters": extras}


def save(data_dir: Path, result: dict) -> None:
    path = data_dir / DISCOVERY_FILE
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def load(data_dir: Path) -> dict | None:
    try:
        result = json.loads((data_dir / DISCOVERY_FILE).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return result if isinstance(result, dict) else None


def stale(result: dict | None, now: datetime | None = None) -> bool:
    if not result or result.get("version") != VERSION or not result.get("checked_utc"):
        return True
    checked = datetime.fromisoformat(result["checked_utc"])
    return (now or datetime.now(UTC)) - checked >= REFRESH_EVERY


def _unset(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def effective(stored: dict, discovered: dict | None, ha_location: dict | None = None) -> dict:
    """Explicit settings over defaults; legacy search caches are ignored.

    The site location has no built-in default: left unset, it is Home
    Assistant's own (``ha_location``, as :func:`save_ha_location` kept it).
    """
    opts = dict(options_meta.DEFAULTS)
    for key, value in stored.items():
        if key in AUTO_KEYS and _unset(value):
            continue  # left empty: default, never a discovery result
        opts[key] = value
    for key in LOCATION_KEYS:
        if _unset(opts.get(key)) and not _unset((ha_location or {}).get(key)):
            opts[key] = ha_location[key]
    for key in AUTO_KEYS:
        if isinstance(opts.get(key), str) and opts[key].strip().lower() == NONE:
            opts[key] = ""
    return opts


def sources(
    stored: dict, discovered: dict | None, ha_location: dict | None = None
) -> dict[str, str]:
    """Where each option's value comes from: "manual", Home Assistant or "default"."""
    out = {}
    for key in options_meta.DEFAULTS:
        if key in stored and not (key in AUTO_KEYS and _unset(stored[key])):
            out[key] = "manual"
        elif key in LOCATION_KEYS and not _unset((ha_location or {}).get(key)):
            out[key] = CORE
        else:
            out[key] = "default"
    return out


def ha_location(data_dir: Path) -> dict:
    """The site location Home Assistant last gave; {} before the first answer."""
    try:
        saved = json.loads((data_dir / HA_LOCATION_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return _location(saved) if isinstance(saved, dict) else {}


def save_ha_location(data_dir: Path, core: dict | None) -> dict:
    """Keep the location from Home Assistant's /api/config for the runs.

    Returns what was kept; a config without a location keeps the last one.
    """
    found = _location(core if isinstance(core, dict) else None)
    if found:
        tmp = data_dir / (HA_LOCATION_FILE + ".tmp")
        tmp.write_text(json.dumps(found), encoding="utf-8")
        tmp.replace(data_dir / HA_LOCATION_FILE)
    return found


def load_options(data_dir: Path) -> dict:
    """Effective options from explicit settings and Home Assistant's location."""
    stored = json.loads((data_dir / "options.json").read_text())
    opts = pv_periods.load(data_dir, effective(stored, None, ha_location(data_dir)))
    if data_store.exists(data_dir / tilt.FILE):
        opts["_tilt_log"] = data_store.read_json(data_dir / tilt.FILE)
    return pv_source.load(data_dir, opts)


def missing_required(opts: dict) -> list[str]:
    keys = (*REQUIRED_KEYS, *LOCATION_KEYS)
    return [key for key in keys if not str(opts.get(key) or "").strip()]
