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


def archive(data: Path, addon: dict | None, now: datetime) -> bytes:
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
        z.writestr("README.txt", readme)
        for path in sorted(data.rglob("*")):
            if path.is_symlink() or not path.is_file() or path.name.startswith(TEMP_PREFIX):
                continue
            try:
                z.writestr("data/" + path.relative_to(data).as_posix(), path.read_bytes())
            except OSError:
                continue  # removed while the archive was being built
    return buffer.getvalue()
