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


def test_archive_replays_hourly_mppt_and_map_without_extra_ha_attributes(tmp_path, monkeypatch):
    import pandas as pd

    from tests.test_addon_shading import history, site

    audit, stats = history("2026-06-01", 12, lambda h: h.hour != 11)
    stats["sensor.two"][0]["unrelated"] = "private"
    stats["sensor.two"][0]["start"] = int(audit.index[0].timestamp() * 1000)
    stats["sensor.elsewhere"] = []
    monkeypatch.setattr(main.pipeline, "DATA", tmp_path)
    monkeypatch.setattr(main.pipeline, "ha_get", lambda *a, **kw: {"attributes": {"unit_of_measurement": "W"}})
    monkeypatch.setattr(main.pipeline, "fetch_statistics", lambda *a: stats)
    now = pd.Timestamp("2026-06-13", tz="UTC")
    _data(tmp_path)
    (tmp_path / "options.json").write_text(json.dumps(site()))
    audit.rename_axis("start_utc").reset_index().to_json(
        tmp_path / "hourly_audit.jsonl.gz", orient="records", lines=True, date_format="iso"
    )
    body = diagnostics.archive(tmp_path, None, now, main.pipeline.shading_map)
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        raw = json.loads(z.read("mppt_hourly_w.json"))
        assert set(raw) == {"sensor.one", "sensor.two"}
        assert raw["sensor.two"][0] == {"start": "2026-06-01T00:00:00+00:00", "mean": 0}
        saved = json.loads(z.read("shading_map.json"))
        assert saved["arrays"][1]["days"] == 12 and saved["current_season"] == "6"

    monkeypatch.syspath_prepend(str(ADDON / "tools"))
    import shade_lab

    assert shade_lab.replay(io.BytesIO(body), None, None)["arrays"] == saved["arrays"]

    def offline(*args, **kwargs):
        raise TimeoutError("private")

    with zipfile.ZipFile(io.BytesIO(diagnostics.archive(tmp_path, None, NOW, offline))) as z:
        assert json.loads(z.read("shading_map.json")) == {"status": "error"}
        assert "data/options.json" in z.namelist()
