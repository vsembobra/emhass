"""The panel reads and switches the add-on's sidebar link through the Supervisor."""

import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import pipeline  # noqa: E402

INFO = {
    "slug": "abc123_emhass_shadow",
    "name": "Solar Reserve",
    "version": "0.20.2",
    "ingress": True,
    "ingress_panel": False,
    "options": {"latitude": 41.0},
}


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@pytest.fixture
def supervisor(monkeypatch):
    state = {"info": dict(INFO), "posts": []}

    def fake_urlopen(request, timeout=0, **kw):
        if request.full_url.endswith("/addons/self/info"):
            return FakeResponse(json.dumps({"result": "ok", "data": state["info"]}).encode())
        body = json.loads(request.data)
        state["posts"].append((request.full_url, body))
        if "ingress_panel" in body:
            state["info"]["ingress_panel"] = body["ingress_panel"]
        return FakeResponse(b'{"result": "ok", "data": {}}')

    monkeypatch.setattr(pipeline.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setenv("SUPERVISOR_TOKEN", "x")
    return state


def test_addon_info_reports_instance_and_sidebar_state(supervisor):
    assert pipeline.addon_info() == {
        "slug": "abc123_emhass_shadow",
        "name": "Solar Reserve",
        "version": "0.20.2",
        "ingress": True,
        "ingress_panel": False,
    }
    # The shared info read still feeds the options sync.
    assert pipeline.supervisor_options() == {"latitude": 41.0}


def test_set_sidebar_link_posts_only_ingress_panel(supervisor):
    info = pipeline.set_sidebar_link(True)
    assert supervisor["posts"] == [
        ("http://supervisor/addons/self/options", {"ingress_panel": True})
    ]
    assert info["ingress_panel"] is True


def test_addon_info_none_without_supervisor(monkeypatch):
    def fail(*a, **kw):
        raise OSError("no supervisor")

    monkeypatch.setattr(pipeline.urllib.request, "urlopen", fail)
    assert pipeline.addon_info() is None


def test_set_sidebar_link_surfaces_supervisor_message(monkeypatch):
    def refuse(request, timeout=0, **kw):
        raise urllib.error.HTTPError(
            request.full_url, 403, "Forbidden", {},
            io.BytesIO(b'{"result": "error", "message": "denied"}'),
        )

    monkeypatch.setattr(pipeline.urllib.request, "urlopen", refuse)
    monkeypatch.setenv("SUPERVISOR_TOKEN", "x")
    with pytest.raises(RuntimeError, match="Supervisor: denied"):
        pipeline.set_sidebar_link(True)
