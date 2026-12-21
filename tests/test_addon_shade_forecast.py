"""Only the affected string can lose output; the forecast may already include it."""

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addon_emhass_shadow" / "tools"))
from shade_forecast import corrections, evaluation_rows, summary  # noqa: E402


@pytest.mark.parametrize(
    "dates,error,expected",
    [
        ([1, 2, 3, 4, 5], 0.1, 1.9),
        ([1, 2, 3, 4, 5], -0.4, 2),
        ([1, 2, 3, 4, 5], 1, 1.6),
        ([1, 1, 2, 3, 4], 1, 2),
    ],
)
def test_discount(dates, error, expected):
    past = pd.DataFrame({"date": dates, "az": 90, "el": 40, "base": 2, "actual": 2 - error})
    rows = pd.DataFrame(
        {"date": 6, "az": [90, 105], "el": 40, "base": 2.0, "actual": 1.7, "hour": 9}
    )
    mapping = {
        "arrays": [
            {
                "cells": [
                    {"az": 90, "el": 40, "suspect": True, "deficit": 40},
                    {"az": 105, "el": 40, "suspect": False, "deficit": 80},
                ]
            }
        ]
    }
    result = corrections(rows, mapping, past)
    assert result.direct.tolist() == pytest.approx([1.6, 2])
    assert result.guarded.tolist() == pytest.approx([expected, 2])
    assert summary(result.assign(pv1_deficit_observed=True))["mapped"]["hours"] == 1
    assert corrections(rows, {}, past).direct.equals(rows.base)


def test_frozen_and_unmatched_readings():
    times = pd.date_range("2026-07-01", periods=5, freq="h", tz="UTC")
    scored = pd.DataFrame({"actual": [1.0, 1.0, 2.0, 3.0, 4.0]}, index=times)
    stats = {
        key: [{"start": t.isoformat(), "mean": value} for t in times]
        for key, value in [("pv1", 750), ("pv2", 1250)]
    }
    clean = evaluation_rows(
        scored, scored.rename(columns={"actual": "pv_measured_kw"}), stats, ["pv1", "pv2"]
    )
    assert clean.pv1_deficit_observed.tolist() == [True, False, False]
