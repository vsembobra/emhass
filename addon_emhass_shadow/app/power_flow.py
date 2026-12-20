"""Read-only telemetry for the overview, independent of the planner's HA snapshot."""

import time

import aiohttp
import pipeline

FIELDS = {
    "solar": "pv_measured_kw",
    "home": "load_kw",
    "battery": "battery_power_kw_raw_sign",
    "grid": "grid_power_kw_raw_sign",
}


class Sensors:
    def __init__(self, opts: dict):
        ent = pipeline.resolve_entities(opts)
        self.ports = {
            port: [(str(e or "").strip(), scale) for e, scale in pipeline._role_pairs(ent, field)]
            for port, field in FIELDS.items()
        }
        self.soc = str(ent["soc"] or "").strip()
        self.grid = str(ent["grid_binary"] or "").strip()
        ids = {e for pairs in self.ports.values() for e, _ in pairs} | {self.soc, self.grid}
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
        soc = pipeline._finite(self.states.get(self.soc))
        result["soc"] = soc if soc is not None and 0 <= soc <= 100 else None
        if self.grid in self.ids:
            grid = self.states.get(self.grid)
            result["grid_state"] = grid if grid in ("on", "off") else "unknown"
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
