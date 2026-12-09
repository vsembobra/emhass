"""The panel's diagnostics download: one ZIP of the add-on's data folder."""

import io
import json
import sys
import threading
import urllib.request
import zipfile
from datetime import UTC, datetime
from http.server import ThreadingHTTPServer
from pathlib import Path

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import diagnostics  # noqa: E402
import main  # noqa: E402

NOW = datetime(2026, 12, 10, 18, 5, tzinfo=UTC)


def _data(tmp_path):
    (tmp_path / "options.json").write_text(json.dumps({"time_zone": "Europe/Berlin"}))
    (tmp_path / "forecast_log.jsonl.gz").write_bytes(b"\x1f\x8b log")
    (tmp_path / "models" / "pv_quantiles_v2").mkdir(parents=True)
    (tmp_path / "models" / "pv_quantiles_v2" / "bundle.pkl").write_bytes(b"model")
    (tmp_path / "shadow_reports").mkdir()
    (tmp_path / "shadow_reports" / "2026-12-09.json").write_text("{}")
    (tmp_path / ".emhass-shadow-forecast_log.jsonl.gz.tmp1").write_bytes(b"half-written")
    return tmp_path


def test_archive_holds_the_whole_data_folder_and_a_readme(tmp_path):
    body = diagnostics.archive(_data(tmp_path), {"version": "0.30.0"}, NOW)
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        names = set(z.namelist())
        readme = z.read("README.txt").decode()
        assert z.read("data/models/pv_quantiles_v2/bundle.pkl") == b"model"
    assert {
        "README.txt",
        "data/options.json",
        "data/forecast_log.jsonl.gz",
        "data/models/pv_quantiles_v2/bundle.pkl",
        "data/shadow_reports/2026-12-09.json",
    } == names  # a half-written temp file is left out
    assert "0.30.0" in readme and "2026-12-10T18:05:00+00:00" in readme
    assert "Europe/Berlin" in readme


def test_archive_without_add_on_info_still_works(tmp_path):
    body = diagnostics.archive(_data(tmp_path), None, NOW)
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        assert "unknown" in z.read("README.txt").decode()


def test_download_is_an_attachment(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DATA", _data(tmp_path))
    monkeypatch.setattr(main.pipeline, "addon_info", lambda: {"version": "0.30.0"})
    server = ThreadingHTTPServer(("127.0.0.1", 0), main.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/api/diagnostics"
        with urllib.request.urlopen(url, timeout=10) as response:
            assert response.headers["Content-Type"] == "application/zip"
            disposition = response.headers["Content-Disposition"]
            assert disposition.startswith('attachment; filename="solar_reserve_diagnostics_')
            assert disposition.endswith('.zip"')
            assert response.headers["Cache-Control"] == "no-store"
            assert zipfile.ZipFile(io.BytesIO(response.read())).testzip() is None
    finally:
        server.shutdown()
        server.server_close()
