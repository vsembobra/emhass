"""Solcast in the shadow: fetched within a daily call budget, logged next to
our forecast; solcast_blend decides whether it reaches the plan."""

import json
import sys
import urllib.error
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import data_store  # noqa: E402
import solcast  # noqa: E402

KEY = "secret-key"
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def _rows(start, hours, kw=2.0):
    """Half-hour Solcast rows covering ``hours`` from ``start``."""
    out = []
    for i in range(2 * hours):
        end = pd.Timestamp(start) + timedelta(minutes=30 * (i + 1))
        out.append(
            {
                "period_end": end.strftime("%Y-%m-%dT%H:%M:%S.0000000Z"),
                "period": "PT30M",
                "pv_estimate": kw + i % 2,
                "pv_estimate10": kw / 2,
                "pv_estimate90": kw * 2,
            }
        )
    return out


class _Fetch:
    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail

    def __call__(self, url, key):
        self.calls.append((url, key))
        if self.fail:
            raise self.fail
        return json.dumps({"forecasts": _rows("2026-12-10T12:00:00Z", 3)})


def test_rooftop_ids_are_split_on_commas():
    assert solcast.rooftop_ids(" a, b,,c ") == ["a", "b", "c"]
    assert solcast.rooftop_ids("") == [] and solcast.rooftop_ids(None) == []


def test_a_first_fetch_asks_each_rooftop_once(tmp_path):
    fetch = _Fetch()
    cache = solcast.cached(tmp_path / "c.json", NOW, fetch, KEY, ["r1", "r2"], 4)
    assert [c[0].split("/")[4] for c in fetch.calls] == ["r1", "r2"]
    assert all(k == KEY and "hours=48" in u for u, k in fetch.calls)
    assert set(cache["forecasts"]) == {"r1", "r2"}
    stored = data_store.read_json(tmp_path / "c.json")
    assert KEY not in json.dumps(stored) and stored["calls"] == 2


def test_the_cache_holds_until_the_budget_spacing(tmp_path):
    path = tmp_path / "c.json"
    solcast.cached(path, NOW, _Fetch(), KEY, ["r1"], 4)  # 4 calls a day: every 6 h
    fetch = _Fetch()
    solcast.cached(path, NOW + timedelta(hours=5), fetch, KEY, ["r1"], 4)
    assert fetch.calls == []
    solcast.cached(path, NOW + timedelta(hours=6), fetch, KEY, ["r1"], 4)
    assert len(fetch.calls) == 1


def test_a_spent_budget_waits_for_the_next_utc_day(tmp_path):
    # Spacing alone keeps within the budget; rooftop changes (or restarts
    # after failures) are what can spend it early.
    path = tmp_path / "c.json"
    solcast.cached(path, NOW, _Fetch(), KEY, ["a", "b"], 4)
    solcast.cached(path, NOW + timedelta(minutes=10), _Fetch(), KEY, ["c", "d"], 4)
    assert data_store.read_json(path)["calls"] == 4
    fetch = _Fetch()
    cache = solcast.cached(path, NOW + timedelta(minutes=20), fetch, KEY, ["c", "d"], 4)
    assert fetch.calls == [] and set(cache["forecasts"]) == {"c", "d"}
    # Another rooftop set with the budget spent: nothing, never the wrong roofs.
    assert solcast.cached(path, NOW + timedelta(minutes=30), fetch, KEY, ["a", "b"], 4) is None
    assert fetch.calls == []
    solcast.cached(path, datetime(2026, 12, 11, 0, 30, tzinfo=UTC), fetch, KEY, ["a", "b"], 4)
    assert len(fetch.calls) == 2


def test_a_failure_keeps_the_stored_forecast_and_counts_the_call(tmp_path):
    path = tmp_path / "c.json"
    solcast.cached(path, NOW, _Fetch(), KEY, ["r1"], 8)
    later = NOW + timedelta(hours=4)
    cache = solcast.cached(path, later, _Fetch(OSError("offline")), KEY, ["r1"], 8)
    assert cache is not None and cache["fetched_utc"] == NOW.isoformat()
    data = data_store.read_json(path)
    assert data["calls"] == 2 and "offline" in data["last_error"]
    assert solcast.cached(path, NOW + timedelta(hours=40), _Fetch(OSError("x")), KEY, ["r1"], 8) is None


def test_a_rate_limit_reply_stops_calls_for_the_day(tmp_path):
    path = tmp_path / "c.json"
    limited = urllib.error.HTTPError("u", 429, "Too Many Requests", {}, None)
    solcast.cached(path, NOW, _Fetch(limited), KEY, ["r1"], 8)
    fetch = _Fetch()
    solcast.cached(path, NOW + timedelta(hours=4), fetch, KEY, ["r1"], 8)
    assert fetch.calls == []
    assert "429" in data_store.read_json(path)["last_error"]


def test_other_rooftops_refetch_at_once(tmp_path):
    path = tmp_path / "c.json"
    solcast.cached(path, NOW, _Fetch(), KEY, ["r1"], 8)
    fetch = _Fetch()
    cache = solcast.cached(path, NOW + timedelta(minutes=10), fetch, KEY, ["r9"], 8)
    assert len(fetch.calls) == 1 and set(cache["forecasts"]) == {"r9"}


def test_hourly_means_half_hours_and_sums_rooftops():
    cache = {
        "fetched_utc": NOW.isoformat(),
        "forecasts": {"a": _rows("2026-12-10T12:00:00Z", 2), "b": _rows("2026-12-10T12:00:00Z", 1)},
    }
    starts = pd.date_range("2026-12-10 11:00", periods=3, freq="h", tz="UTC")
    block = solcast.hourly(cache, starts)
    # 11:00 not covered; 12:00 both roofs, mean of 2.0 and 3.0 each; 13:00 only roof a.
    assert block["p50"] == [None, 5.0, None]
    assert block["p10"] == [None, 2.0, None] and block["p90"] == [None, 8.0, None]
    assert block["fetched_utc"] == NOW.isoformat()


def test_hourly_without_a_cache_is_none():
    assert solcast.hourly(None, pd.date_range("2026-12-10", periods=2, freq="h", tz="UTC")) is None


@pytest.mark.parametrize("bad", [{"forecasts": "x"}, {"forecasts": [{"period_end": "bad"}]}, {}])
def test_a_malformed_reply_is_a_failure_not_a_crash(tmp_path, bad):
    path = tmp_path / "c.json"
    cache = solcast.cached(path, NOW, lambda url, key: json.dumps(bad), KEY, ["r1"], 8)
    assert cache is None and "last_error" in data_store.read_json(path)


def test_the_shadow_is_off_without_a_key_and_a_rooftop(tmp_path, monkeypatch):
    import pipeline

    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    starts = pd.date_range("2026-12-10 12:00", periods=3, freq="h", tz="UTC")
    fetch = _Fetch()
    assert pipeline.solcast_shadow({"solcast_api_key": KEY}, starts, NOW, fetch) is None
    assert pipeline.solcast_shadow({"solcast_rooftop_id": "r1"}, starts, NOW, fetch) is None
    assert fetch.calls == []


def test_the_shadow_logs_hourly_solcast(tmp_path, monkeypatch):
    import pipeline

    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    starts = pd.date_range("2026-12-10 12:00", periods=4, freq="h", tz="UTC")
    opts = {"solcast_api_key": KEY, "solcast_rooftop_id": "r1", "solcast_daily_calls": 6}
    block = pipeline.solcast_shadow(opts, starts, NOW, _Fetch())
    assert block["p50"] == [2.5, 2.5, 2.5, None] and block["fetched_utc"] == NOW.isoformat()
    # 6 calls a day for one rooftop: the next fetch 4 h later.
    fetch = _Fetch()
    pipeline.solcast_shadow(opts, starts, NOW + timedelta(hours=3), fetch)
    assert fetch.calls == []


def test_diagnostics_never_carry_the_api_key(tmp_path):
    import io
    import zipfile

    import diagnostics

    (tmp_path / "options.json").write_text(
        json.dumps({"time_zone": "UTC", "solcast_api_key": KEY, "solcast_rooftop_id": "r1"})
    )
    blob = diagnostics.archive(tmp_path, {"version": "x"}, NOW)
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        options = json.loads(z.read("data/options.json"))
        assert KEY.encode() not in b"".join(z.read(n) for n in z.namelist())
    assert options["solcast_api_key"] == "***" and options["solcast_rooftop_id"] == "r1"


def test_settings_never_send_the_key_back():
    import options_meta

    groups = options_meta.options_view(
        {"solcast_api_key": KEY, "solcast_rooftop_id": "ab12-cd34", "solcast_daily_calls": 4}
    )
    items = {i["key"]: i for g in groups for i in g["items"]}
    assert items["solcast_api_key"]["value"] == "" and items["solcast_api_key"]["is_set"] is True
    assert items["solcast_rooftop_id"]["value"] == "ab12-cd34"
    assert KEY not in json.dumps(groups)
    unset = {i["key"]: i for g in options_meta.options_view({}) for i in g["items"]}
    assert unset["solcast_api_key"]["is_set"] is False


def test_solcast_settings_are_checked():
    import options_meta

    assert options_meta.coerce_option("solcast_api_key", f"  {KEY} ") == KEY
    assert options_meta.coerce_option("solcast_rooftop_id", "ab12-cd34 ,ef56-7890") == "ab12-cd34, ef56-7890"
    with pytest.raises(ValueError):
        options_meta.coerce_option("solcast_rooftop_id", "https://solcast.com/x")
    assert options_meta.coerce_option("solcast_daily_calls", "6") == 6
    with pytest.raises(ValueError):
        options_meta.coerce_option("solcast_daily_calls", "0")


def test_the_supervisor_schema_accepts_the_solcast_settings():
    schema = (ADDON / "config.yaml").read_text()
    for line in ("solcast_api_key: password?", "solcast_rooftop_id: str?", "solcast_daily_calls: int(1,50)?"):
        assert line in schema


def test_saving_the_key_does_not_echo_it(tmp_path, monkeypatch):
    import pipeline

    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    monkeypatch.setattr(pipeline, "supervisor_options", lambda: {})
    posted = {}
    monkeypatch.setattr(pipeline, "_post_options", lambda opts: posted.update(opts))
    reply = pipeline.update_options({"solcast_api_key": KEY, "solcast_rooftop_id": "r1"})
    assert posted["solcast_api_key"] == KEY and reply["saved"]["solcast_api_key"] == "***"
    assert reply["saved"]["solcast_rooftop_id"] == "r1"
