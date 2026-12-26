"""The panel's chart library is bundled and served by the add-on itself."""

import gzip
import re
import sys
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import main  # noqa: E402


def test_split_panel_assets_are_served_locally():
    app = ADDON / "app"
    html = (app / "panel.html").read_text()
    assert 'type="module"' in html and "cdn" not in html.lower()
    assert "./vendor/echarts.min.js?v=" in html
    assert b"Apache License" in (app / "vendor" / "LICENSE").read_bytes()
    assert b"5.5.1" in (app / "vendor" / "echarts.min.js").read_bytes()
    assets = [asset for asset in (app / "assets").iterdir() if asset.suffix in {".js", ".css"}]
    entry = next(f for f in assets if f.match("panel-*.js")).read_text()
    for tab in ("Settings", "History", "Plan", "Learning", "Forecast"):
        assert any(f.match(tab + "-*.js") for f in assets)
    for asset in assets:
        assert re.fullmatch(r"[\w-]+-[\w-]{8}\.(js|css)", asset.name)
        if asset.name.startswith("panel-"):
            assert f'"./assets/{asset.name}"' in html
        else:
            assert asset.name not in html and asset.name in entry
    server = ThreadingHTTPServer(("127.0.0.1", 0), main.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}/"
        with urllib.request.urlopen(base, timeout=5) as response:
            assert response.headers["Cache-Control"] == "no-cache"
            assert response.read().decode() == html
        for asset in [*assets, app / "vendor" / "echarts.min.js"]:
            url = base + asset.relative_to(app).as_posix() + "?v=test"
            mime = "text/css" if asset.suffix == ".css" else "application/javascript"
            with urllib.request.urlopen(url, timeout=5) as response:
                assert response.headers["Content-Type"].startswith(mime)
                assert response.read() == asset.read_bytes()
                assert "immutable" in response.headers["Cache-Control"]
                assert response.headers["Vary"] == "Accept-Encoding"
            request = urllib.request.Request(url, headers={"Accept-Encoding": "br, gzip"})
            with urllib.request.urlopen(request, timeout=5) as response:
                assert response.headers["Content-Encoding"] == "gzip"
                assert gzip.decompress(response.read()) == asset.read_bytes()
        for path in ("assets/History-00000000.js", "assets/../main.py", "assets/main.py"):
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(base + path, timeout=5)
            assert exc.value.code == 404
    finally:
        server.shutdown()
        server.server_close()


def test_static_compression_respects_gzip_opt_out():
    assert not main._accepts_gzip("gzip;q=0, br")
    assert not main._accepts_gzip("deflate, gzip; q=0.00")
    assert main._accepts_gzip("GZip; q=0.5")


def test_overview_shows_pending_array_dates_without_loading_editor(monkeypatch):
    opts = {"panel_name": "East", "panel_mppt": "sensor.east", "_pv_starts": {"sensor.east": "2026-10-11"}}
    change = {"date": "2026-10-11", "before": 0, "after": 4}
    monkeypatch.setattr(main.pv_periods, "notices", lambda opts: {"sensor.east": change})
    assert main._pv_notices(opts) == [{"name": "East", **change}]
    assert main._pv_notices({}) == []


SRC = ADDON / "frontend" / "src"


def test_a_page_failure_is_not_reported_as_a_lost_connection():
    """Every exception while drawing used to land in the fetch's catch."""
    panel = (SRC / "runtime.js").read_text(encoding="utf-8")
    load = panel[panel.index("async function load()") : panel.index("function renderStatus")]
    fetching, drawing = load.split("const [latest, status, todayData] = data;")
    assert "panelOnline = false" in fetching and "panelOnline = false" not in drawing
    assert "panelError = String(" in drawing
    ui = (SRC / "overviewCards.js").read_text(encoding="utf-8")
    assert "if (panelError) alerts.push(t('panel_error'" in ui


def test_metrics_endpoint_keeps_the_last_fourteen_reports_for_savings(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    monkeypatch.setattr(main, "DATA", tmp_path)
    days = [{"savings": {"actual": n}} for n in range(16)]
    (tmp_path / "metrics.jsonl").write_text("".join(json.dumps(day) + "\n" for day in days))
    replies = []
    handler = SimpleNamespace(path="/api/metrics", _json=lambda code, data: replies.append((code, data)))
    main.Handler.do_GET(handler)
    assert replies == [(200, {"days": days[-14:]})]


def test_figures_missing_from_a_stored_block_do_not_break_the_page():
    """`x.toFixed` on a field an older stored block lacks threw and took the
    whole page down: every figure goes through fx(), which prints a dash."""
    panel = (SRC / "learningCards.js").read_text(encoding="utf-8")
    assert ".toFixed(" not in panel
    panel = (SRC / "format.js").read_text(encoding="utf-8")
    assert panel.count(".toFixed(") == 1
    assert 'function fx(v, digits) { return typeof v === "number"' in panel


def test_panels_row_with_several_arrays_shows_no_undefined_figures():
    """With several arrays or inverters the orientation is not fitted: the
    stored block is {"skipped": ...} and the row must say so, not print undefined."""
    panel = (SRC / "learningCards.js").read_text(encoding="utf-8")
    assert 'if (g && g.skipped) rows.push([t("learn_panels"), t("learn_panels_settings")' in panel
    assert "tilt: g.tilt_deg" not in panel and "az: g.azimuth_deg" not in panel


def test_live_power_endpoint_reads_configured_sensors_without_the_plan_snapshot(monkeypatch):
    from types import SimpleNamespace

    from tests.test_addon_pipeline_run import default_options

    monkeypatch.setattr(main.pipeline, "options", default_options)
    monkeypatch.setattr(main.pipeline, "_STATES", {"sensor.inverter_load_power": {"state": "9999"}})
    monkeypatch.setattr(main.pipeline, "_STATES_AT", main.pipeline.time.monotonic())
    monkeypatch.setenv("SUPERVISOR_TOKEN", "test")

    def state(request, **kwargs):
        from io import BytesIO

        if request.full_url.endswith("/sensor.inverter_load_ups_power"):
            return BytesIO(b'{"state":"450"}')
        return BytesIO(b'{"state":"1200"}')

    monkeypatch.setattr(urllib.request, "urlopen", state)
    replies = []
    handler = SimpleNamespace(path="/api/power_flow", _json=lambda code, data: replies.append((code, data)))
    main.Handler.do_GET(handler)
    assert replies == [(200, {
        "backup": 0.45, "non_backup": 0.75,
        "solar": 1.2, "home": 1.2, "grid": 1.2, "battery": 1.2, "soc": None, "grid_state": "unknown",
    })]


def test_live_power_subscription_and_stream_events(monkeypatch):
    import json
    from contextlib import nullcontext
    from unittest.mock import AsyncMock, MagicMock

    from tests.test_addon_pipeline_run import default_options

    opts = default_options()
    pv = opts["entity_pv_power"]
    monkeypatch.setattr(main.pipeline, "options", lambda: opts)
    monkeypatch.setenv("SUPERVISOR_TOKEN", "test")
    ws = MagicMock()
    ws.send_json = AsyncMock()
    ws.receive_json = AsyncMock(side_effect=[
        {"type": "auth_required"}, {"type": "auth_ok"},
        {"type": "result", "success": True},
        {"type": "event", "event": {"a": {pv: {"s": "2100"}}}},
        TimeoutError(),
        {"type": "event", "event": {"c": {pv: {"+": {"s": "1700"}}}}},
        OSError("connection closed"),
    ])
    session = MagicMock()
    session.ws_connect.return_value = nullcontext(ws)
    monkeypatch.setattr(main.power_flow.aiohttp, "ClientSession", lambda: nullcontext(session))
    server = ThreadingHTTPServer(("127.0.0.1", 0), main.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/power_flow?stream=1"
        with urllib.request.urlopen(url, timeout=5) as response:
            assert response.headers.get_content_type() == "text/event-stream"
            first, ping, second = response.read().decode().strip().split("\n\n")
        assert json.loads(first.removeprefix("data: "))["solar"] == 2.1
        assert ping.startswith("event: ping")
        assert json.loads(second.removeprefix("data: "))["solar"] == 1.7
        command = ws.send_json.await_args.args[0]
        assert command["type"] == "subscribe_entities"
        assert set(command["entity_ids"]) == {
            opts["entity_" + role] for role in (
                "pv_power", "grid_power", "battery_power", "load_power", "critical_load_power", "battery_soc", "grid_status"
            )
        }
    finally:
        server.shutdown()
        server.server_close()


def test_settings_hide_nothing_behind_a_switch():
    source = "".join(p.read_text(encoding="utf-8") for p in SRC.glob("*") if p.suffix in {".js", ".tsx"})
    assert "settings-advanced" not in source and "settings_advanced" not in source
    assert "basicSettings" not in source


def test_sensor_search_metadata(monkeypatch):
    rows = [
        {"entity_id": "switch.z", "attributes": {}},
        {"entity_id": "sensor.pv1", "state": "1900", "attributes": {
            "friendly_name": "PV1 Восток", "unit_of_measurement": "W", "unrelated": "private",
        }},
    ]
    monkeypatch.setattr(main.pipeline, "ha_get", lambda *a, **kw: rows)
    handler = object.__new__(main.Handler)
    handler.path = "/api/entity_ids"
    replies = []
    handler._json = lambda code, data: replies.append((code, data))
    handler.do_GET()
    code, data = replies.pop()
    assert code == 200 and data["entity_ids"] == ["sensor.pv1", "switch.z"]
    assert data["details"]["sensor.pv1"] == {"name": "PV1 Восток", "unit": "W"}


def test_history_no_longer_renders_forecast_review_tables():
    ui = "".join(p.read_text(encoding="utf-8") for p in SRC.glob("*") if p.suffix in {".js", ".tsx"})
    for title in ("Сравнение источников солнца", "Средняя ошибка по часам", "Насколько точен прогноз"):
        assert title not in ui
    assert "renderSavings(" in ui and "renderJournal(" in ui
