"""Read-only telemetry for the overview, independent of the planner's HA snapshot."""

import asyncio
import time
from bisect import bisect_left
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import aiohttp
import discovery
import pipeline

FIELDS = {
    "solar": "pv_measured_kw",
    "home": "load_kw",
    "battery": "battery_power_kw_raw_sign",
    "grid": "grid_power_kw_raw_sign",
}


def power_ports(ent):
    return {
        port: [(str(e or "").strip(), scale) for e, scale in pipeline._role_pairs(ent, field)]
        for port, field in FIELDS.items() if field in ent["mean_sensors"]
    }


class Sensors:
    def __init__(self, opts: dict):
        ent = pipeline.resolve_entities(opts)
        self.ports = power_ports(ent)
        self.ent = ent
        self.backup = pipeline._role_pairs(ent, "critical_load_kw")
        self.separate = self.backup != self.ports.get("home")
        self.phases = ent["ct_pairs"]
        self.soc = str(ent["soc"] or "").strip()
        self.grid = str(ent["grid_binary"] or "").strip()
        ids = {e for pairs in self.ports.values() for e, _ in pairs} | {self.soc, self.grid} | set(ent.get("banks", {}))
        ids.update(e for e, _ in self.backup)
        ids.update(e for pair in self.phases for e in pair)
        self.ids = {
            e for e in ids if e and e.lower() != "none" and pipeline._plain_number(e) is None
        }
        self.states = {}

    def values(self) -> dict:
        """Positive battery/grid power supplies the house. Never sum a partial set."""
        result = {}
        for port, pairs in self.ports.items():
            parts = []
            for entity, scale in pairs:
                value = pipeline._finite(self.states.get(entity, entity))
                parts.append(None if value is None else value * scale)
            total = pipeline.sum_parts(parts)
            result[port] = None if total is None else round(total, 3)
        result["soc"] = pipeline.site_soc(self.ent, self.states.get)
        if self.grid in self.ids:
            grid = self.states.get(self.grid)
            result["grid_state"] = grid if grid in ("on", "off") else "unknown"
        home = result.get("home")
        off = result.get("grid_state") == "off"

        def read(entity):
            return pipeline._finite(self.states.get(entity, entity))

        if self.phases:
            result["phases"] = [
                round((read(ext) - read(internal)) / 1000, 3)
                if not off and read(ext) is not None and read(internal) is not None else None
                for ext, internal in self.phases
            ]
        backup = pipeline.sum_parts([
            None if read(entity) is None else read(entity) * scale for entity, scale in self.backup
        ])
        if off and (self.ent["ct_backup"] or backup is None):
            backup = home
        if self.ent["ct_backup"] and not off:
            if (home is None or backup is None or backup > home + .05
                    or any(v is None or v < -.05 for v in result["phases"])):
                backup = None
            elif backup >= -.05:
                backup = min(home, max(0., backup))
        if backup is not None and backup < 0:
            backup = None
        result["backup"] = round(backup, 3) if backup is not None else None
        result["non_backup"] = None
        if self.separate:
            if off:
                result["non_backup"] = 0.0
            elif home is not None and backup is not None and home + .05 >= backup:
                result["non_backup"] = round(max(0., home - backup), 3)
        return result

    def snapshot(self) -> dict:
        for entity in self.ids:
            try:
                state = pipeline.ha_get(f"/api/states/{entity}", timeout=2, fresh=True)
                self.states[entity] = state["state"]
            except (OSError, ValueError, TypeError, KeyError):
                self.states.pop(entity, None)
        return self.values()

    def update(self, event: dict) -> None:
        """HA subscribe_entities sends compressed additions, changes and removals."""
        for entity, state in event.get("a", {}).items():
            if entity in self.ids:
                self.states[entity] = state.get("s")
        for entity, diff in event.get("c", {}).items():
            if entity in self.ids and "s" in diff.get("+", {}):
                self.states[entity] = diff["+"]["s"]
        for entity in event.get("r", []):
            self.states.pop(entity, None)

    async def stream(self, send) -> None:
        if not self.ids:
            return  # an empty HA filter would subscribe to every entity
        async with aiohttp.ClientSession() as session:
            async with session.ws_connect(pipeline.SUPERVISOR_WS, heartbeat=10) as ws:
                await ws.receive_json(timeout=8)
                await ws.send_json({"type": "auth", "access_token": pipeline._token()})
                if (await ws.receive_json(timeout=8)).get("type") != "auth_ok":
                    return
                await ws.send_json(
                    {"id": 1, "type": "subscribe_entities", "entity_ids": sorted(self.ids)}
                )
                previous = None
                sent = time.monotonic()
                while True:
                    try:
                        message = await ws.receive_json(
                            timeout=max(0.1, 8 - (time.monotonic() - sent))
                        )
                    except TimeoutError:
                        if previous is None:
                            return
                        send(None)
                        sent = time.monotonic()
                        continue
                    if message["type"] == "result" and not message.get("success"):
                        return
                    if message["type"] != "event":
                        continue
                    self.update(message["event"])
                    values = self.values()
                    if values != previous:
                        send(values)
                        previous = values
                        sent = time.monotonic()
                    elif time.monotonic() - sent >= 8:
                        send(None)
                        sent = time.monotonic()


# One immutable-by-convention checkpoint shared by the panel's browser tabs.
# Leave the most recent minute uncached for Recorder's delayed writes.
_prefix = None


def integrate(ports, samples, start, end):
    """Return positive/negative kWh and measured seconds per net port."""
    result = {}
    for port, pairs in ports.items():
        readings = [pipeline._plain_number(entity) for entity, _ in pairs]
        changes = []
        for i, (entity, _) in enumerate(pairs):
            changes.extend((at, i, value) for at, value in samples.get(entity, []) if at < end)
        last = start
        incoming = outgoing = covered = 0.0
        for at, index, value in sorted(changes, key=lambda change: change[0]) + [(end, 0, None)]:
            if at > last and None not in readings:
                kw = sum(readings[i] * scale for i, (_, scale) in enumerate(pairs))
                seconds = (at - last).total_seconds()
                if kw >= 0 or port in ("battery", "grid"):
                    incoming += max(kw, 0) * seconds / 3600
                    outgoing += max(-kw, 0) * seconds / 3600
                    covered += seconds
            readings[index] = value
            last = max(start, at)
        result[port] = (incoming, outgoing, covered)
    return result


DIRECTIONS = {
    "grid": ("import", "export"),
    "battery": ("discharge", "charge"),
    "home": ("home",),
    "solar": ("solar",),
}


# Solarman profile items remain stable when the owner renames HA entities.
COUNTERS = {
    "import": "energy_import",
    "export": "energy_export",
    "charge": "battery_charge",
    "discharge": "battery_discharge",
    "home": "load_consumption",
    "solar": "production",
}


def counter_sources(ports):
    """Match each configured power input to counters on that same inverter."""
    try:
        registry = asyncio.run(pipeline._ws_request({"type": "config/entity_registry/list"}, timeout=5))
    except (aiohttp.ClientError, OSError, RuntimeError, KeyError, ValueError):
        return {}, {}
    devices, items = {}, {}
    for entry in registry or []:
        if not isinstance(entry, dict) or entry.get("platform") != "solarman" or entry.get("disabled_by"):
            continue
        device = (entry.get("config_entry_id"), entry.get("device_id"))
        entity = entry.get("entity_id", "")
        if not all(device) or not entity.startswith("sensor."):
            continue
        role = discovery._item_key(entry)
        devices[entity] = (device, role)
        items[device, role] = entity
    daily, totals = {}, {}
    for port, pairs in ports.items():
        # A single inverter's meter cannot represent a site-wide net sum.
        if len(pairs) != 1:
            continue
        device, role = devices.get(pairs[0][0], (None, None))
        expected = {"home": "load", "solar": "pv"}.get(port, port)
        if role != expected + "_power_sensor":
            continue
        for name in DIRECTIONS[port]:
            for prefix, counters in (("today", daily), ("total", totals)):
                if sensor := items.get((device, f"{prefix}_{COUNTERS[name]}_sensor")):
                    counters[name] = sensor
    return daily, totals


def counter_states(counters, midnight=None):
    """Read current kWh. A positive reading left over from yesterday is stale."""
    result = {}
    for key, entity in counters.items():
        try:
            state = pipeline.ha_get("/api/states/" + entity, timeout=3, fresh=True)
            scale = {"Wh": 0.001, "kWh": 1, "MWh": 1000}.get(state["attributes"]["unit_of_measurement"])
            value = pipeline._finite(state.get("state"))
            if value is None or value < 0 or scale is None:
                continue
            if midnight and value:
                updated = pipeline._state_at(state)
                if updated is None or updated < midnight:
                    continue
            result[key] = value * scale
        except (OSError, KeyError, TypeError, ValueError):
            continue
    return result


def intervals(ports, history, spans):
    """Split at UTC boundaries before rounding. Keep the state at each left edge."""
    samples = {
        e: pipeline.gauge_samples(history.get(e, []), 1)
        for pairs in ports.values() for e, _ in pairs
    }
    for start, end in spans:
        window = {
            e: series[max(0, bisect_left(series, (start,)) - 1):bisect_left(series, (end,))]
            for e, series in samples.items()
        }
        row = {}
        for port, values in integrate(ports, window, start, end).items():
            covered = values[2]
            row[port + "_s"] = covered
            for i, key in enumerate(DIRECTIONS[port]):
                row[key] = values[i] if covered else None
        yield row


def today(opts, now=None):
    """Energy since site midnight, independent of the optimization cycle."""
    now = now or datetime.now(UTC)
    tz = ZoneInfo(opts["time_zone"])
    midnight = datetime.combine(now.astimezone(tz).date(), datetime.min.time(), tz).astimezone(UTC)
    ports = Sensors(opts).ports
    daily, _ = counter_sources(ports)
    readings = counter_states(daily, midnight)
    if readings.keys() == COUNTERS.keys():
        return dict(readings, partial=[])
    try:
        result = _power_today(ports, midnight, now)
    except (OSError, ValueError):
        if not readings:
            raise
        result = {"partial": []}
    result.update(readings)
    result["partial"] = [
        port for port in result["partial"] if not all(k in readings for k in DIRECTIONS[port])
    ]
    result["partial_fields"] = [
        key for port in result["partial"] for key in DIRECTIONS[port] if key not in readings
    ]
    return result


def _power_today(ports, midnight, now):
    global _prefix
    start, base = midnight, {}
    cached = _prefix
    if cached and cached[:2] == (midnight, ports) and cached[2] <= now:
        start, base = cached[2:]
    ids = {
        e
        for pairs in ports.values()
        for e, _ in pairs
        if e and e.lower() != "none" and pipeline._plain_number(e) is None
    }
    history = pipeline.fetch_history(start, now, sorted(ids))
    samples = {e: pipeline.gauge_samples(states, 1) for e, states in history.items()}

    def cumulative(end):
        delta = integrate(ports, samples, start, end)
        return {
            k: tuple(a + b for a, b in zip(base.get(k, (0, 0, 0)), v, strict=True))
            for k, v in delta.items()
        }

    if history and now - start > timedelta(minutes=5):
        cutoff = now - timedelta(minutes=1)
        base = cumulative(cutoff)
        start = cutoff
        _prefix = (midnight, ports, start, base)
    result = {"partial": []}
    for key, (positive, negative, covered) in cumulative(now).items():
        if covered and covered + 1 < (now - midnight).total_seconds():
            result["partial"].append(key)
        primary = {"grid": "import", "battery": "discharge"}.get(key, key)
        result[primary] = round(positive, 2) if covered else None
        if key in ("grid", "battery"):
            result["export" if key == "grid" else "charge"] = (
                round(negative, 2) if covered else None
            )
    return result
