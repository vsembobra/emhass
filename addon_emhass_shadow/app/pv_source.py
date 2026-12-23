"""Notice a replaced PV power sensor on a single-inverter setup.

History recorded by another sensor may hold another quantity: one inverter's
output instead of the sum of two taught a model half the station's power. An
inverter set has a fingerprint for this; a lone sensor is told apart here.
"""

import hashlib
import json
from datetime import timedelta

import data_store
import numpy as np

STATE_FILE = "pv_source.json"
PREFIX = "pv:"
MIN_HOURS = 12
MIN_DAYS = 2
MIN_KW = 0.3
SAME_WITHIN = 0.1
MIN_CORRELATION = 0.8
LOOKBACK_DAYS = 14


def read(root) -> dict:
    try:
        state = data_store.read_json(root / STATE_FILE)
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) and state.get("entity") else {}


def _replacement(state, entity):
    payload = json.dumps([state.get("id"), state["entity"], entity])
    return PREFIX + hashlib.sha256(payload.encode()).hexdigest()[:12]


def load(root, opts):
    """Isolate an unverified replacement even if the recorder is offline."""
    state = read(root)
    entity = str(opts.get("entity_pv_power") or "").strip()
    pending = state and entity and entity != state["entity"] and not opts.get("extra_inverters")
    opts["_pv_source"] = _replacement(state, entity) if pending else state.get("id")
    return opts


def verdict(pairs) -> str:
    """"same", "different" or "unknown" from (hour, old kW, new kW) of shared hours."""
    rows = [p for p in pairs if None not in p[1:] and max(p[1:]) >= MIN_KW]
    if len(rows) < MIN_HOURS or len({hour.date() for hour, _, _ in rows}) < MIN_DAYS:
        return "unknown"
    old, new = np.array([p[1:] for p in rows], dtype=float).T
    # A frozen or unrelated old sensor proves nothing about the new one.
    if old.std() == 0 or new.std() == 0 or np.corrcoef(old, new)[0, 1] < MIN_CORRELATION:
        return "unknown"
    return "same" if abs(new.sum() / old.sum() - 1) <= SAME_WITHIN else "different"


def check(root, opts, compare, now) -> None:
    """Follow the configured sensor; `compare(old, new, start, end)` gives the shared hours.

    A rename or an equivalent sensor changes nothing. Without enough shared
    hours the question stays open and is asked again the next day.
    """
    entity = str(opts.get("entity_pv_power") or "").strip()
    if not entity:
        return
    state = read(root)
    if not state or opts.get("extra_inverters"):
        # First sight, or an inverter set with its own fingerprint.
        fresh = {"entity": entity, "id": None}
        if state != fresh:
            data_store.write_json(root / STATE_FILE, fresh)
        return
    if state["entity"] == entity:
        return
    today = now.date().isoformat()
    if state.get("asked") == [entity, today]:
        return
    end = now.replace(minute=0, second=0, microsecond=0)
    result = verdict(compare(state["entity"], entity, end - timedelta(days=LOOKBACK_DAYS), end))
    if result == "unknown":
        state["asked"] = [entity, today]
    else:
        identity = _replacement(state, entity) if result == "different" else state.get("id")
        state = {"entity": entity, "id": identity}
    data_store.write_json(root / STATE_FILE, state)
