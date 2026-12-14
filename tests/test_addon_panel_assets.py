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


@pytest.mark.parametrize("asset", ["panel_state.js", "panel_ui.js"])
def test_panel_modules_are_served_locally(asset):
    panel = (ADDON / "app" / "panel.html").read_text()
    assert f'<script src="{asset}"></script>' in panel
    server = ThreadingHTTPServer(("127.0.0.1", 0), main.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/{asset}"
        with urllib.request.urlopen(url, timeout=10) as response:
            assert response.headers["Content-Type"].startswith("application/javascript")
            assert response.read() == (ADDON / "app" / asset).read_bytes()
            # Never served from the browser cache: an old script next to a
            # new page fails there, and the panel showed "no connection".
            assert response.headers["Cache-Control"] == "no-cache"
    finally:
        server.shutdown()
        server.server_close()


def test_echarts_is_bundled_and_served_offline():
    panel = (ADDON / "app" / "panel.html").read_text(encoding="utf-8")
    assert '<script src="vendor/echarts.min.js"></script>' in panel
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
        assert b"Apache License" in body[:2000] and b'version="5.5.1"' in body
    finally:
        server.shutdown()


def test_a_page_failure_is_not_reported_as_a_lost_connection():
    """Every exception while drawing used to land in the fetch's catch."""
    panel = (ADDON / "app" / "panel.html").read_text(encoding="utf-8")
    load = panel[panel.index("async function load()") : panel.index("function renderMetrics")]
    fetching, drawing = load.split("const [latest, history, status, metrics, dailyData, todayData] = data;")
    assert "panelOnline = false" in fetching and "panelOnline = false" not in drawing
    assert "panelError = String(" in drawing
    ui = (ADDON / "app" / "panel_ui.js").read_text(encoding="utf-8")
    assert "if (panelError) alerts.push(t('panel_error'" in ui


def test_figures_missing_from_a_stored_block_do_not_break_the_page():
    """`x.toFixed` on a field an older stored block lacks threw and took the
    whole page down: every figure goes through fx(), which prints a dash."""
    panel = (ADDON / "app" / "panel.html").read_text(encoding="utf-8")
    assert panel.count(".toFixed(") == 1  # inside fx() itself
    assert 'function fx(v, digits) { return typeof v === "number"' in panel


def test_panels_row_with_several_arrays_shows_no_undefined_figures():
    """With several arrays or inverters the orientation is not fitted: the
    stored block is {"skipped": ...} and the row must say so, not print undefined."""
    panel = (ADDON / "app" / "panel.html").read_text(encoding="utf-8")
    assert 'if (g && g.skipped) rows.push([t("learn_panels"), t("learn_panels_settings")' in panel
    assert "tilt: g.tilt_deg" not in panel and "az: g.azimuth_deg" not in panel
