"""Summary lines for several inverters and PV arrays (Russian, like the rest)."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd

ADDON = Path(__file__).resolve().parent.parent / "addon_emhass_shadow"
sys.path.insert(0, str(ADDON / "src"))
sys.path.insert(0, str(ADDON / "app"))

import pipeline  # noqa: E402

from tests.test_addon_multi_state import _setup  # noqa: E402
from tests.test_addon_pipeline_run import fake_site  # noqa: E402, F401

WEST = {"name": "Запад", "kwp": 3.0, "tilt_deg": 30.0, "azimuth_deg": 270.0}


def _lines(report) -> list[str]:
    return report["summary"].splitlines()


def test_rebuilt_history_is_reported(fake_site):  # noqa: F811
    _setup(fake_site, "parallel")
    info = {"changed": True, "rebuilt_rows": 312, "excluded_rows": 48}
    report = pipeline.run(inverter_set_refresh=info)
    line = (
        "• Состав инверторов или датчик солнца изменился: история пересобрана за 312 ч, 48 ч исключены "
        "из обучения — прогноз уточнится за несколько дней"
    )
    assert line in _lines(report)
    notification = [s for s in fake_site["services"] if s[1] == "create" and s[2]["notification_id"] == "emhass_shadow_plan"]
    assert line in notification[-1][2]["message"].splitlines()


def test_failed_rebuild_is_reported(fake_site):  # noqa: F811
    _setup(fake_site, "parallel")
    report = pipeline.run(inverter_set_refresh={"error": "recorder timeout"})
    assert (
        "• Состав инверторов или датчик солнца изменился, но историю пересобрать не удалось — "
        "попробую при следующем расчёте"
    ) in _lines(report)


def test_no_refresh_no_line(fake_site):  # noqa: F811
    _setup(fake_site, "parallel")
    assert "Состав инверторов" not in pipeline.run()["summary"]


def _audit(peak_kw: float, days_ago: float = 2.0, pv_filter: str = "keep") -> pd.DataFrame:
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    index = pd.date_range(now - timedelta(days=20), now - timedelta(hours=1), freq="h")
    audit = pd.DataFrame({"pv_measured_kw": 1.0, "pv_filter": "keep"}, index=index)
    at = now - timedelta(days=days_ago)
    audit.loc[at, "pv_measured_kw"] = peak_kw
    audit.loc[at, "pv_filter"] = pv_filter
    return audit


def test_pv_above_the_configured_arrays_is_hinted():
    opts = {"panel_kwp": 7.0, "extra_pv_arrays": [WEST], "extra_inverters": []}
    now = datetime.now(UTC)
    assert pipeline._pv_capacity_note(_audit(11.5), opts, now) == (
        "• ⚠️ Выработка доходила до 11,5 кВт — больше суммарной мощности полей (10 кВтп): "
        "возможно, не добавлено поле панелей"
    )
    assert pipeline._pv_capacity_note(_audit(10.9), opts, now) is None  # within 1.1 x 10 kWp
    assert pipeline._pv_capacity_note(_audit(15.0, days_ago=16), opts, now) is None  # older than 14 days
    assert pipeline._pv_capacity_note(_audit(15.0, pv_filter="inverter_set"), opts, now) is None  # not clean
    with_extra = {"panel_kwp": 7.0, "extra_pv_arrays": [], "extra_inverters": [{"name": "B"}]}
    assert "до 9 кВт" in pipeline._pv_capacity_note(_audit(9.0), with_extra, now)
    single = {"panel_kwp": 7.0, "extra_pv_arrays": [], "extra_inverters": []}
    assert pipeline._pv_capacity_note(_audit(15.0), single, now) is None  # single installs: no line


def test_pv_hint_reaches_the_summary(fake_site, monkeypatch):  # noqa: F811
    _setup(fake_site, "parallel")
    original = pipeline.update_audit

    def update_audit(site, ent, backfill_days=1.0):
        audit, appended = original(site, ent, backfill_days)
        audit = audit.copy()
        audit.loc[audit.index[-3], ["pv_measured_kw", "pv_filter"]] = [12.0, "keep"]
        return audit, appended

    monkeypatch.setattr(pipeline, "update_audit", update_audit)
    report = pipeline.run()
    assert any(line.startswith("• ⚠️ Выработка доходила до 12 кВт") and "(7 кВтп)" in line for line in _lines(report))
