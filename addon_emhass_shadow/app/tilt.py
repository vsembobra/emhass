"""Manual seasonal tilt. A planned date is a reminder, never a measurement."""

import hashlib
import json
from datetime import date, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import data_store
import pv_periods

from emhass.pv_quantiles import annual_tilts

FILE = "tilt_log.json"


def changes(opts, array):
    if not (array.get("tilt_schedule") or "").startswith("manual:"):
        return None
    return {
        event["date"]: event["angle"]
        for event in opts.get("_tilt_log", [])
        if event["id"] == pv_periods.identity(array) and pv_periods.active(array, event["date"])
    }


def status(opts, now):
    log = opts.get("_tilt_log", [])
    result = {"rows": [], "journal": sorted(log, key=lambda e: e["date"], reverse=True)}
    try:
        today = now.astimezone(ZoneInfo(opts.get("time_zone") or "UTC")).date()
    except (ValueError, ZoneInfoNotFoundError):
        return result
    result["today"] = today.isoformat()
    for array in pv_periods.arrays(opts):
        history = changes(opts, array)
        if history is None or not pv_periods.active(array, result["today"]):
            continue
        try:
            steps = annual_tilts(array["tilt_schedule"].removeprefix("manual:"))
            initial = float(array["tilt_deg"])
        except (TypeError, ValueError):
            continue  # The settings editor reports invalid Supervisor options.
        if not steps:
            continue
        dates = [
            (date.fromisoformat(f"{year}-{day}"), angle)
            for year in (today.year - 1, today.year, today.year + 1)
            for day, angle in steps.items()
        ]
        last = max(history, default="")
        angle = history.get(last, initial)
        due, target = max(entry for entry in dates if entry[0] <= today)
        pending = angle != target
        if not pending:
            due, target = min(entry for entry in dates if entry[0] > today)
        result["rows"].append(
            {
                "id": pv_periods.identity(array),
                "name": array["name"],
                "angle": angle,
                "last": last,
                "due": due.isoformat(),
                "target": target,
                "pending": pending,
                "soon": not pending and target != angle and due <= today + timedelta(days=3),
                "earliest": max(array.get("start") or "", due.isoformat(), last),
            }
        )
    # Reject buttons from another tab, day or configuration, including a stale "all".
    result["revision"] = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()[
        :20
    ]
    return result


def confirm(root, opts, now, body):
    """Called under the options lock. Validate the whole batch before publishing it."""
    state = status(opts, now)
    day = body.get("date")
    ids = body.get("ids")
    if (
        not isinstance(day, str)
        or date.fromisoformat(day).isoformat() != day
        or day > state["today"]
        or not isinstance(ids, list)
        or not ids
        or not all(isinstance(key, str) for key in ids)
    ):
        raise ValueError("Invalid tilt confirmation")
    pending = [r for r in state["rows"] if r["pending"] and r["id"] in ids]
    if (
        body.get("revision") != state["revision"]
        or len(set(ids)) != len(ids)
        or sorted(r["id"] for r in pending) != sorted(ids)
        or any(day < r["earliest"] for r in pending)
    ):
        raise ValueError("Stale or invalid tilt confirmation")
    log = list(opts.get("_tilt_log", []))
    for row in pending:
        log.append(
            {
                "id": row["id"],
                "name": row["name"],
                "date": day,
                "due": row["due"],
                "before": row["angle"],
                "angle": row["target"],
                "recorded": now.isoformat(),
            }
        )
    data_store.write_json(root / FILE, log)
    return status(dict(opts, _tilt_log=log), now)
