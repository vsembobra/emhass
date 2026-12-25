"""Fixed-power loads. Only a confirmed start confers permission to stop a device."""

import math
import time
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import data_store
import deferrable
import pipeline
import power_flow
import settings_lists

POLL = 15
# Reject sustained deficits, allow brief clouds. SOC, grid and budget veto immediately.
BRIDGE_S = 180
GRID_TOLERANCE = 0.15
DISCHARGE_NOISE = 0.05
START_HEADROOM = 2  # percentage points
DEFAULT_COOLDOWN = 900


def plan_for(report, opts, now):
    """Compare against the actual local hour's reserve and planned end SOC."""
    try:
        adv = report["advisory"]
        age = (now - datetime.fromisoformat(report["issue_utc"])).total_seconds()
        i = int(age // 3600)
        if age < 0 or age > (opts.get("replan_minutes", 120) + 65) * 60 or i >= 24:
            return None
        if adv.get("writes_paused") or adv.get("apply_errors") or adv.get("outage_now"):
            return None
        opt = adv.get("optimizer") or {}
        if (
            opt.get("floor_relaxed")
            or report["data"].get("optimizer_error")
            or report["data"].get("weather_stale")
            or not opt.get("soc_opt")
        ):
            return None
        floors = [adv["recommended_floor_soc"], adv["floor_profile"][i]["floor_soc"]]
        if adv.get("current_floor_soc") is not None:
            floors.append(adv["current_floor_soc"])
        if i + 1 < len(adv["floor_profile"]):
            floors.append(adv["floor_profile"][i + 1]["floor_soc"])
        limits = report["data"].get("battery_limits") or report["replay"]["options"]
        floor = max(*floors, limits["min_soc_pct"] / 100, opts["min_soc_pct"] / 100)
        target = opt["soc_opt"][i]
        result = {
            "floor": floor * 100,
            "target": target * 100,
            "ceiling": opts.get("max_soc_pct", 100),
            "capacity": limits["capacity_kwh"],
            "efficiency": limits["discharge_efficiency"],
            "limit": min(limits["max_discharge_kw"], opts["max_discharge_kw"]),
            "curtailed": opt["p_curtail_kw"][i] if opt.get("p_curtail_kw") else 0,
        }
        if (
            all(math.isfinite(x) for x in (*floors, *result.values()))
            and 0 <= floor <= 1
            and 0 <= target <= 1
            and 0 < result["efficiency"] <= 1
            and result["capacity"] > 0
            and result["limit"] > 0
        ):
            return result
    except (KeyError, TypeError, ValueError, IndexError, OverflowError, AttributeError):
        pass
    return None


def scheduled_end(row, recommendation, now):
    if (
        not recommendation
        or not recommendation.get("sunny")
        or row["name"] != recommendation["name"]
    ):
        return None
    if abs(recommendation["energy_kwh"] - row["hours"] * row["power_kw"]) > 0.01:
        return None
    start = datetime.fromisoformat(recommendation["start_utc"]).timestamp()
    end = start + row["hours"] * 3600
    return end if start <= now.timestamp() < end else None


def decide(row, state, now, power, plan, running):
    """No HA I/O. UTC elapsed seconds for budgets, local clock for the window."""
    ts = now.timestamp()
    power_kw = row["power_kw"]
    budget = row.get("battery_kwh", 1.0)
    wait = row.get("delay_s", 180)
    result = {"name": row.get("name", ""), "mode": row["mode"], "power_kw": power_kw}
    if state.get("date") != now.date().isoformat():
        state.update(date=now.date().isoformat(), seconds=0, used=0.0)
    elapsed = max(0, ts - state.get("tick", ts))
    state["tick"] = ts
    if elapsed > POLL * 3:
        state.pop("since", None)
    if running:
        state["seconds"] = state.get("seconds", 0) + elapsed
        # Charge the whole observed discharge to this budget, never assume
        # the boiler's share of a branch that may include other consumers.
        draw = power.get("battery")
        if draw is None or elapsed > POLL * 3:
            draw = power_kw
        state["used"] = state.get("used", 0.0) + max(0, draw) * elapsed / 3600
    result.update(used_kwh=round(state.get("used", 0.0), 3), budget_kwh=budget)

    def finish(reason, keep=False):
        if reason != "waiting" and not (reason == "start" and row["mode"] == "observe"):
            state.pop("since", None)
        if reason != "bridge":
            state.pop("deficit", None)
        return dict(result, reason=reason, want=keep)

    if power.get("grid_state") != "on":
        return finish("grid")
    if not plan:
        return finish("plan")
    if any(
        pipeline._finite(power.get(k)) is None for k in ("solar", "home", "soc", "grid", "battery")
    ):
        return finish("missing")
    home, solar, soc, grid, battery = (
        power[k] for k in ("home", "solar", "soc", "grid", "battery")
    )
    if min(home, solar) < 0 or not 0 <= soc <= 100:
        return finish("missing")
    if running and elapsed > POLL * 3:
        return finish("missing")
    if state.get("seconds", 0) >= row["hours"] * 3600:
        return finish("duration")
    window = deferrable._window_minutes(row.get("window"))
    minute = now.hour * 60 + now.minute
    if not deferrable._inside(minute, window):
        return finish("window")
    if not running and (
        not deferrable._fits(minute, BRIDGE_S / 60 + 1, window)
        or state["seconds"] + BRIDGE_S > row["hours"] * 3600
    ):
        return finish("window")
    if row["mode"] == "schedule" and ts + (0 if running else BRIDGE_S) >= state.get(
        "scheduled_end", 0
    ):
        return finish("window")
    if ts < state.get("blocked_until", 0):
        return finish("cooldown")
    # Allow a bounded dip relative to the plan, never relative to the reserve.
    floor = max(
        plan["floor"],
        row.get("min_soc", 60),
        min(
            plan.get("ceiling", 100) - START_HEADROOM,
            plan["target"] - 100 * budget / plan["capacity"],
        ),
    )
    result["floor"] = round(floor, 1)
    if soc <= floor or (not running and soc < floor + START_HEADROOM):
        return finish("reserve")
    if grid > GRID_TOLERANCE:
        return finish("import")
    if battery > plan["limit"]:
        return finish("limit")
    remaining = min(budget - state.get("used", 0.0), (soc - floor) * plan["capacity"] / 100)
    if (budget > 0 and remaining <= 0) or (budget == 0 and battery > DISCHARGE_NOISE):
        return finish("budget")
    if running:
        if battery > DISCHARGE_NOISE or solar <= 0.05:
            if battery > DISCHARGE_NOISE and battery * POLL / 3600 >= remaining:
                return finish("budget")
            if ts - state.setdefault("deficit", ts) >= BRIDGE_S:
                return finish("deficit")
            return finish("bridge", True)
        return finish("running", True)

    # A charging battery may be fed by the grid. Require both the PV balance
    # and a measured sink. Do not count forecast curtailment twice.
    free = max(0.0, min(solar - home, -grid - battery))
    if (
        budget > 0
        and soc >= max(plan.get("ceiling", 100) - 2, plan["target"])
        and solar >= max(0.5, home - 0.05)
        and power_kw * BRIDGE_S / (3600 * plan["efficiency"]) <= remaining
        and power_kw <= plan["limit"]
        and abs(grid) <= GRID_TOLERANCE
        and abs(battery) <= DISCHARGE_NOISE
    ):
        free = max(free, plan["curtailed"])
    result["free_kw"] = round(free, 2)
    deficit = max(0.0, power_kw - free) / plan["efficiency"]
    if (
        free < power_kw * 0.5
        or deficit > plan["limit"]
        or deficit * BRIDGE_S / 3600 > remaining
        or battery > DISCHARGE_NOISE
    ):
        return finish("shortfall")
    if ts - state.setdefault("since", ts) < wait:
        return finish("waiting")
    return finish("start", True)


def live_power(opts, now):
    """Fresh real measurements only. Stable binary state and zero PV can be old."""
    sensors = power_flow.Sensors(opts)
    ids = {e for pairs in sensors.ports.values() for e, _ in pairs}
    banks = set(sensors.ent.get("banks") or [sensors.soc])
    if len(sensors.ports) != 4 or not ids <= sensors.ids or sensors.grid not in sensors.ids:
        return {}
    for entity in ids | banks | {sensors.grid}:
        item = pipeline.ha_get("/api/states/" + entity, timeout=2, fresh=True)
        value = item["state"]
        if entity != sensors.grid:
            unit = item["attributes"].get("unit_of_measurement")
            if unit != ("%" if entity in banks else "W") or pipeline._finite(value) is None:
                return {}
            at = datetime.fromisoformat(item.get("last_reported") or item["last_updated"])
            age = (now - at).total_seconds()
            idle_pv = float(value) == 0 and any(entity == k for k, _ in sensors.ports["solar"])
            if age < -10 or (age > (1200 if entity in banks else 120) and not idle_pv):
                return {}
        sensors.states[entity] = value
    values = sensors.values()
    # Protect the weakest independent bank, not merely the weighted average.
    values["soc"] = min(float(sensors.states[k]) for k in banks)
    return values


def device(entity):
    item = pipeline.ha_get("/api/states/" + entity, timeout=2, fresh=True)
    climate = entity.startswith("climate.")
    if climate and not {"off", "heat"} <= set(item["attributes"].get("hvac_modes", [])):
        return None, None
    on = "heat" if climate else "on"
    if item["state"] not in (on, "off"):
        return None, None
    return item["state"] == on, datetime.fromisoformat(item["last_changed"]).timestamp()


def command(entity, turn_on):
    payload = {"entity_id": entity}
    if entity.startswith("climate."):
        payload["hvac_mode"] = "heat" if turn_on else "off"
        pipeline.ha_service("climate", "set_hvac_mode", payload, timeout=5)
    else:
        pipeline.ha_service("switch", "turn_on" if turn_on else "turn_off", payload, timeout=5)


class Controller:
    """Serialize starts. Record intent before I/O, then verify the HA state transition."""

    def __init__(self, path):
        self.path = path
        self.states = data_store.read_json(path) if data_store.exists(path) else {}
        for state in self.states.values():
            state.pop("since", None)
        self.saved = 0

    def save(self, ts):
        data_store.write_json(self.path, self.states)
        self.saved = ts

    def control(self, row, s, now, power, plan, enabled, busy):
        entity = row["entity"]
        ts = now.timestamp()
        status = {"name": row["name"], "mode": row["mode"], "power_kw": row["power_kw"]}
        cooldown = row.get("cooldown_s", DEFAULT_COOLDOWN)
        if s.get("config") != row:
            s.pop("since", None)
            s["config"] = row
        active, changed = device(entity)
        if active is None:
            s.pop("since", None)
            return dict(status, reason="device")
        if "pending" in s:
            if active and s["pending"] - 2 <= changed <= s["pending"] + 45:
                s["owned"] = changed
            elif not active and ts - s["pending"] < 45:
                return dict(status, reason="pending")
            else:
                s["blocked_until"] = ts + cooldown
            del s["pending"]
            # The durable pending record already covers an interrupted ack.
            if not active:
                self.save(ts)
        if not active and "stopping" in s:
            s.pop("stopping")
            s.pop("owned", None)
            s.pop("row", None)
            s["blocked_until"] = ts + cooldown
            self.save(ts)
        if "owned" in s and (not active or changed != s["owned"]):
            # Manual override or a restart of the target entity.
            s.pop("owned")
            s.pop("stopping", None)
            s.pop("row", None)
            s.update(blocked_until=ts + cooldown, manual_day=now.date().isoformat())
            self.save(ts)
        if (active and "owned" not in s) or s.get("manual_day") == now.date().isoformat():
            s.pop("since", None)
            return dict(status, reason="manual")
        if not active and busy:
            s.pop("since", None)
            return dict(status, reason="busy")

        result = decide(row, s, now, power, plan, active)
        if active and (not enabled or s.get("row") != row or s.get("stopping")):
            result.update(want=False, reason=s.get("stop_reason", "disabled"))
        if active and not result["want"]:
            if ts >= s.get("stopping", 0):
                s.update(
                    stopping=ts + 45, stop_reason=result["reason"], blocked_until=ts + cooldown
                )
                # A full disk must never prevent a protective shutdown.
                try:
                    self.save(ts)
                finally:
                    command(entity, False)
        elif not active and enabled and result["want"]:
            s.update(pending=ts, row=row)
            s.pop("stop_reason", None)
            try:
                self.save(ts)
            except OSError:
                s.pop("pending")
                raise
            command(entity, True)
        elif active and ts - self.saved >= 60:
            self.save(ts)
        return result

    def tick(self, opts, latest, now, power=None):
        try:
            rows = settings_lists.deferrable_loads(opts.get("deferrable_loads", []))
        except ValueError:
            rows = []
        auto = {r["entity"]: r for r in rows if r.get("mode") in ("surplus", "schedule")}
        managed = {k: s["row"] for k, s in self.states.items() if "owned" in s or "pending" in s}
        for key, state in self.states.items():
            if key not in auto and not key.startswith("observe:"):
                state.pop("since", None)
        if not managed and not any(r.get("mode") for r in rows):
            return []
        try:
            now = now.astimezone(ZoneInfo(opts["time_zone"]))
            report = latest() or {}
            plan = plan_for(report, opts, now)
            recommendations = report.get("advisory", {}).get("deferrable") or []
            if power is None:
                power = live_power(opts, now)
        except Exception:
            power, plan, recommendations = {}, None, []
        results = []
        busy = bool(managed)
        for key, row in (managed | auto).items():
            s = self.states.setdefault(key, {})
            try:
                if row["mode"] == "schedule" and key not in managed:
                    i = rows.index(row)
                    end = (
                        scheduled_end(row, recommendations[i], now)
                        if i < len(recommendations)
                        else None
                    )
                    s["scheduled_end"] = end or 0
                results.append(
                    self.control(row, s, now, power, plan, key in auto, busy and key not in managed)
                )
            except Exception as exc:
                s.pop("since", None)
                results.append({"name": row["name"], "mode": row["mode"], "reason": "device"})
                print("Load control:", key, type(exc).__name__, flush=True)
            busy |= "owned" in s or "pending" in s
        for i, row in enumerate(rows):
            if row.get("mode") == "observe":
                s = self.states.setdefault(f"observe:{i}", {})
                if s.get("row") != row:
                    s.clear()
                    s["row"] = row
                result = decide(row, s, now, power, plan, False)
                if row.get("entity"):
                    try:
                        active, _ = device(row["entity"])
                        if active is not False:
                            result.update(reason="manual" if active else "device", want=False)
                            s.pop("since", None)
                    except Exception:
                        result.update(reason="device", want=False)
                results.append(result)
        return results


def watch(data, latest, state):
    controller = None
    while True:
        try:
            if controller is None:
                controller = Controller(data / "flex_control.json")
            try:
                opts = pipeline.options()
                if any(
                    r.get("mode") in ("surplus", "schedule")
                    for r in opts.get("deferrable_loads", [])
                ):
                    # The Supervisor may have revoked permission since the last plan.
                    stored = pipeline.supervisor_options()
                    if not stored or stored.get("deferrable_loads") != opts["deferrable_loads"]:
                        opts = {}
            except Exception:
                opts = {}
            state["flexible"] = controller.tick(opts, latest, datetime.now(UTC))
        except Exception as exc:
            print("Load control unavailable:", type(exc).__name__, flush=True)
        time.sleep(POLL)
