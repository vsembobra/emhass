"""The panel's chart library is bundled and served by the add-on itself."""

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


@pytest.mark.parametrize("asset", ["panel.css", "panel.js"])
def test_panel_modules_are_served_locally(asset):
    panel = (ADDON / "app" / "panel.html").read_text()
    assert f'"{asset}"' in panel
    mime = "text/css" if asset.endswith(".css") else "application/javascript"
    server = ThreadingHTTPServer(("127.0.0.1", 0), main.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/{asset}"
        with urllib.request.urlopen(url, timeout=10) as response:
            assert response.headers["Content-Type"].startswith(mime)
            assert response.read() == (ADDON / "app" / asset).read_bytes()
            # Never served from the browser cache: an old script next to a
            # new page fails there, and the panel showed "no connection".
            assert response.headers["Cache-Control"] == "no-cache"
    finally:
        server.shutdown()
        server.server_close()


def test_echarts_is_bundled_and_served_offline():
    panel = (ADDON / "app" / "panel.html").read_text(encoding="utf-8")
    assert '<script defer src="vendor/echarts.min.js"></script>' in panel
    assert "cdn" not in panel.lower()  # no internet needed to draw the charts
    server = ThreadingHTTPServer(("127.0.0.1", 0), main.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/vendor/echarts.min.js"
        with urllib.request.urlopen(url, timeout=10) as response:
            body = response.read()
            assert response.headers["Content-Type"].startswith("application/javascript")
            assert "max-age" in response.headers["Cache-Control"]
        assert b"5.5.1" in body and b"Apache License" in (ADDON / "app" / "vendor" / "LICENSE").read_bytes()
    finally:
        server.shutdown()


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
    assert panel.count(".toFixed(") == 1  # inside fx() itself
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
