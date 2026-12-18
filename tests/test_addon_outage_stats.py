"""Outage statistics for the owner's automations (a message to the neighbours)."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon_emhass_shadow" / "app"))

import pipeline  # noqa: E402
import policy  # noqa: E402

from emhass.outage_log import OutageEvent  # noqa: E402
from tests.test_addon_pipeline_run import fake_site  # noqa: E402, F401

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


def _event(days_ago, hours, source="measured", interrupted=False):
    start = NOW - timedelta(days=days_ago)
    end = None if hours is None else start + timedelta(hours=hours)
    return OutageEvent(start, end, source, interrupted)


SERIES = [_event(20, 1), _event(15, 2), _event(10, 3), _event(5, 4), _event(2, 9)]


def test_the_usual_length_is_the_middle_half_of_the_outages():
    stats = policy.outage_stats(SERIES, NOW)
    assert (stats["typical_from_h"], stats["typical_to_h"], stats["count"]) == (2.0, 4.0, 5)
    assert stats["typical_text"] == "2–4 ч"
    assert (stats["week_count"], stats["week_hours"]) == (2, 13.0)


def test_a_few_outages_are_not_called_usual():
    stats = policy.outage_stats(SERIES[1:], NOW)
    assert stats["count"] == 4
    assert stats["typical_from_h"] is stats["typical_to_h"] is stats["typical_text"] is None


def test_only_outages_measured_from_start_to_end_tell_the_usual_length():
    noise = [
        _event(40, 20),  # older than the month
        _event(3, 48, "scheduled"),
        _event(12, 10, interrupted=True),
        _event(6, 0.02),  # a blink nobody was told about
        _event(0.1, None),  # going on now
    ]
    stats = policy.outage_stats(SERIES + noise, NOW)
    assert (stats["typical_from_h"], stats["typical_to_h"], stats["count"]) == (2.0, 4.0, 5)
    # The one going on now does count for the week, with the hours it has so far.
    assert (stats["week_count"], stats["week_hours"]) == (3, 15.4)


def test_an_outage_across_the_start_of_the_week_counts_its_hours_inside_it():
    stats = policy.outage_stats([_event(7.25, 8)], NOW)  # 6 h before the week, 2 h in it
    assert (stats["week_count"], stats["week_hours"]) == (1, 2.0)


def test_a_grid_back_for_a_few_minutes_is_one_outage():
    stats = policy.outage_stats([_event(2, 1), _event(2 - 1.2 / 24, 1)], NOW)
    assert (stats["week_count"], stats["count"]) == (1, 1)


def test_no_outages_give_zeros():
    stats = policy.outage_stats([], NOW)
    assert (stats["week_count"], stats["week_hours"], stats["count"]) == (0, 0.0, 0)


@pytest.mark.parametrize(
    ("low", "high", "text"),
    [
        (2.0, 4.0, "2–4 ч"),
        (1.4, 3.9, "1,5–4 ч"),
        (2.9, 3.1, "около 3 ч"),
        (0.1, 4.0, "до 4 ч"),
        (0.2, 0.6, "10–35 мин"),
        (0.05, 0.06, "около 5 мин"),
    ],
)
def test_the_usual_length_reads_like_speech(low, high, text):
    assert policy.duration_range_text(low, high) == text


def test_the_run_publishes_the_statistics_before_the_next_outage(fake_site, monkeypatch):  # noqa: F811
    posted = {}
    monkeypatch.setattr(
        pipeline, "ha_post_state", lambda entity, state, attributes: posted.update({entity: (state, attributes)})
    )
    now = datetime.now(UTC)
    events = [
        OutageEvent(now - timedelta(days=d), now - timedelta(days=d) + timedelta(hours=h), "measured")
        for d, h in ((20, 1), (15, 2), (10, 3), (5, 4), (2, 9))
    ]
    monkeypatch.setattr(pipeline, "load_outage_events", lambda: events)
    fake_site["setup"](publish_sensors=True)
    pipeline.run()
    state, attributes = posted["sensor.emhass_shadow_outage_stats"]
    assert state == 13.0
    assert (attributes["typical_text"], attributes["count"], attributes["week_count"]) == ("2–4 ч", 5, 2)
