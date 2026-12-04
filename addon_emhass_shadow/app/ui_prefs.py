"""Panel preferences per Home Assistant user: language and hidden chart lines.

Browser storage is per address (local IP, remote URL and the companion apps
each keep their own) and the Home Assistant apps may wipe it, so the add-on
keeps the choice in /data. Ingress names the viewer in X-Remote-User-Id.
Only a small, validated shape is stored: nothing from the request is
executed or used as a path.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

FILE = "ui_prefs.json"
_KEY_RE = re.compile(r"^[a-z0-9_]{1,40}$")
_USER_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_MAX_CHARTS = 10
_MAX_SERIES = 30
_LOCK = threading.Lock()


def user_key(header: str | None) -> str:
    """The ingress user id, or "default" without one (direct access, tests)."""
    value = (header or "").strip()
    return value if _USER_RE.match(value) else "default"


def clean(prefs) -> dict:
    """Keep only {"lang": "ru"|"en", "hidden": {chart: [series, ...]}}."""
    out: dict = {}
    if not isinstance(prefs, dict):
        return out
    if prefs.get("lang") in ("ru", "en"):
        out["lang"] = prefs["lang"]
    hidden = prefs.get("hidden")
    if isinstance(hidden, dict):
        charts = {}
        for chart, series in list(hidden.items())[:_MAX_CHARTS]:
            if not (isinstance(chart, str) and _KEY_RE.match(chart) and isinstance(series, list)):
                continue
            names = sorted({s for s in series if isinstance(s, str) and _KEY_RE.match(s)})[:_MAX_SERIES]
            if names:
                charts[chart] = names
        out["hidden"] = charts
    return out


def _read_all(data_dir: Path) -> dict:
    try:
        stored = json.loads((data_dir / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return stored if isinstance(stored, dict) else {}


def load(data_dir: Path, user: str) -> dict:
    return clean(_read_all(data_dir).get(user))


def save(data_dir: Path, user: str, prefs) -> dict:
    """Merge the given fields into the user's preferences and return them."""
    with _LOCK:
        stored = _read_all(data_dir)
        merged = {**clean(stored.get(user)), **clean(prefs)}
        stored[user] = merged
        tmp = data_dir / (FILE + ".tmp")
        tmp.write_text(json.dumps(stored, ensure_ascii=False), encoding="utf-8")
        tmp.replace(data_dir / FILE)
    return merged
