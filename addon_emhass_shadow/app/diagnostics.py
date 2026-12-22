"""The panel's diagnostics download: one ZIP of the add-on's data folder.

Everything the forecast and the plan are built from — logs, measurements,
reports, weather, models and settings — so a forecast miss can be replayed
offline. Read only. The archive holds the site's coordinates: the panel says
so next to the button.
"""

from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime
from pathlib import Path

TEMP_PREFIX = ".emhass-shadow-"  # data_store's half-written files
SECRET_MARKERS = ("api_key", "token", "password", "secret")


def _redacted_options(raw: bytes) -> bytes:
    """options.json without secrets (the Solcast API key and the like)."""
    try:
        options = json.loads(raw)
    except ValueError:
        return b"{}"  # unreadable: better nothing than a key
    if isinstance(options, dict):
        for key, value in options.items():
            if value and any(m in key.lower() for m in SECRET_MARKERS):
                options[key] = "***"
    return json.dumps(options, ensure_ascii=False, indent=1).encode()


def archive(data: Path, addon: dict | None, now: datetime, shading_map=None) -> bytes:
    """ZIP bytes: README.txt, then every file under ``data`` as data/<path>."""
    try:
        time_zone = json.loads((data / "options.json").read_text()).get("time_zone", "UTC")
    except (OSError, ValueError, AttributeError):
        time_zone = "unknown"
    readme = (
        "Solar Reserve diagnostics\n"
        f"version: {(addon or {}).get('version') or 'unknown'}\n"
        f"created: {now.isoformat()}\n"
        f"time_zone: {time_zone}\n"
        "data/ is the add-on's data folder as it was at that moment.\n"
        "It holds the site's coordinates: share it privately.\n"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        if shading_map is not None:
            hourly = {}
            try:
                result = shading_map(now, hourly=hourly)
            except Exception:
                # Recorder downtime must never prevent a diagnostics download.
                result = {"status": "error"}
            z.writestr("shading_map.json", json.dumps(result, ensure_ascii=False))
            if hourly:
                z.writestr("mppt_hourly_w.json", json.dumps(hourly))
                readme += "mppt_hourly_w.json contains hourly HA means in watts before filtering.\n"
        z.writestr("README.txt", readme)
        for path in sorted(data.rglob("*")):
            if path.is_symlink() or not path.is_file() or path.name.startswith(TEMP_PREFIX):
                continue
            try:
                name = path.relative_to(data).as_posix()
                body = path.read_bytes()
                z.writestr("data/" + name, _redacted_options(body) if name == "options.json" else body)
            except OSError:
                continue  # removed while the archive was being built
    return buffer.getvalue()
