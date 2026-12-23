"""A replaced PV sensor must not leave the old sensor's history in the model."""

import json
import math
from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from tests.test_addon_multi_audit import SITE, _now_hour, _old_row, _write_audit
from tests.test_addon_pipeline_run import default_options

import ensemble_v3  # isort: skip
import pipeline  # isort: skip
import pv_source  # isort: skip

NOW = datetime(2026, 12, 4, 12, 20, tzinfo=UTC)
OLD, NEW = "sensor.inverter_pv_power", "sensor.inverters_pv_power"


def shared(scale, hours=48, old=lambda kw: kw):
    def compare(a, b, start, end):
        assert (a, b) == (OLD, NEW)
        rows = []
        for i in range(hours):
            at = end - timedelta(hours=hours - i)
            kw = max(0.0, 3 * math.sin((at.hour - 6) / 12 * math.pi))
            rows.append((at, old(kw), None if scale is None else kw * scale))
        return rows

    return compare


def switch(root, compare, entity=NEW, now=NOW):
    pv_source.check(root, {"entity_pv_power": OLD}, None, now)
    pv_source.check(root, {"entity_pv_power": entity}, compare, now)
    return pv_source.load(root, {})["_pv_source"], pv_source.read(root)


def test_sum_of_two_inverters_is_another_quantity(tmp_path):
    identity, state = switch(tmp_path, shared(2.0))
    assert identity.startswith("pv:") and state["entity"] == NEW
    ent = pipeline.resolve_entities({**default_options(), "_pv_source": identity})
    assert pipeline.inverter_set_fingerprint(ent) == identity


@pytest.mark.parametrize("scale", [0.95, 1.0, 1.08])
def test_equivalent_sensor_keeps_the_history(tmp_path, scale):
    identity, state = switch(tmp_path, shared(scale))
    assert identity is None and state == {"entity": NEW, "id": None}


@pytest.mark.parametrize(
    "compare",
    [shared(None), shared(2.0, hours=10), shared(2.0, old=lambda kw: 1.0), shared(2.0, old=lambda kw: None)],
    ids=["no new data", "too few hours", "frozen old sensor", "old sensor gone"],
)
def test_no_proof_changes_nothing_and_is_asked_again_tomorrow(tmp_path, compare):
    identity, state = switch(tmp_path, compare)
    assert identity is None and state["entity"] == OLD
    opts = {"entity_pv_power": NEW}
    pv_source.check(tmp_path, opts, lambda *a: pytest.fail("asked today"), NOW)
    pv_source.check(tmp_path, opts, shared(2.0), NOW + timedelta(days=1))
    assert pv_source.read(tmp_path)["entity"] == NEW and pv_source.read(tmp_path)["id"]


def test_rebuild_replaces_pv_and_never_drops_the_load(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "DATA", tmp_path)
    recent, old = _now_hour() - timedelta(hours=5), _now_hour() - timedelta(days=40)
    path = tmp_path / "hourly_audit.jsonl"
    _write_audit(path, [_old_row(old, critical_load_kw=1.0), _old_row(recent, critical_load_kw=1.0)])

    def fetch(start, end, entities):  # the load sensor has no history left
        stamp = (start - timedelta(minutes=1)).isoformat()
        return {NEW: [{"entity_id": NEW, "state": "2000", "last_changed": stamp}]}

    monkeypatch.setattr(pipeline, "fetch_history", fetch)
    monkeypatch.setattr(pipeline, "fetch_statistics", lambda *a: {})
    ent = pipeline.resolve_entities(
        {**default_options(), "entity_pv_power": NEW, "_pv_source": "pv:abc"}
    )
    assert pipeline.refresh_inverter_set(SITE, ent, 365) == {
        "changed": True, "rebuilt_rows": 1, "excluded_rows": 1,
    }
    audit = pipeline._read_audit()
    assert audit.loc[pd.Timestamp(recent), "pv_measured_kw"] == pytest.approx(2.0)
    assert audit.loc[pd.Timestamp(old), "pv_filter"] == "inverter_set"
    assert audit["load_kw"].tolist() == [1.0, 1.0] and set(audit["load_filter"]) == {"keep"}
    assert set(audit["inverter_set"]) == {"pv:abc"}
    assert pipeline.refresh_inverter_set(SITE, ent, 365)["changed"] is False


def test_shared_hours_come_from_both_sensors(monkeypatch):
    def fetch(start, end, entities):
        stamp = (start - timedelta(minutes=1)).isoformat()
        return {e: [{"entity_id": e, "state": s, "last_changed": stamp}]
                for e, s in zip(entities, ("1000", "2000"), strict=True)}

    monkeypatch.setattr(pipeline, "fetch_history", fetch)
    start = datetime(2026, 12, 1, tzinfo=UTC)
    pairs = pipeline.shared_pv_hours(OLD, NEW, start, start + timedelta(days=5))
    assert len(pairs) == 120 and {p[1:] for p in pairs} == {(1.0, 2.0)}


def test_ecmwf_joins_before_v3_is_ready():
    issue = pd.Timestamp("2026-12-04T00:00Z")
    n = 26
    entry = {
        "issue_utc": issue.isoformat(),
        "starts_utc": [t.isoformat() for t in pd.date_range(issue, periods=n, freq="h")],
        "baseline_kw": [1.0] * n,
        "ecmwf_kw": [2.0] * n,
    }
    entry["ecmwf_kw"][7] = None
    plan, paired = [1.0] * n, [None] * n
    plan[8] = 1.3  # a promoted candidate
    paired[9] = 1.0  # V3 already owns this hour
    report = {"near": {}, "ahead": {}}
    out = ensemble_v3.blend_cold(entry, plan, paired, [0.0] * n, [1.4] * n, report)
    assert out[:5] == [1.0] * 5 and out[25] == 1.0  # near hours and day two
    assert out[5:10] == [1.4, 1.4, 1.0, 1.3, 1.0]  # bounded by P90
    assert report == {"near": {}, "ahead": {"cold": 17}}
    entry["ecmwf_kw"] = None
    assert ensemble_v3.blend_cold(entry, plan, paired, [0.0] * n, [1.4] * n, report) == plan
    json.dumps(report)


def test_unverified_sensor_has_stable_isolated_history(tmp_path):
    switch(tmp_path, shared(None))
    opts = {"entity_pv_power": NEW}
    pending = pv_source.load(tmp_path, opts)["_pv_source"]
    assert pending and pending.startswith("pv:")
    pv_source.check(tmp_path, opts, shared(2), NOW + timedelta(days=1))
    assert pv_source.load(tmp_path, opts)["_pv_source"] == pending
