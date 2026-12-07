"""PV features summed over several differently oriented arrays (PvArrays)."""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent))

from emhass.pv_quantiles import (  # noqa: E402
    PvArrays,
    PvGeometry,
    PvQuantileBundle,
    clear_sky_power_kw,
    plane_power_kw,
)
from test_pv_quantiles import FAST_PARAMS, needs_lightgbm  # noqa: E402

EAST = PvGeometry(45.0, 34.0, 25, 90, 4.0)
WEST = PvGeometry(45.0, 34.0, 25, 270, 3.0, estimated_from_data=True)
SOUTH = PvGeometry(45.0, 34.0, 25, 180, 7.0)
DAY = pd.date_range(datetime(2026, 6, 21, tzinfo=UTC), periods=24, freq="h")


def test_single_geometry_unchanged():
    series = clear_sky_power_kw(SOUTH, DAY)
    assert series.name == "clearsky_kw"
    assert 6.0 < series.max() < 7.5  # one plane, scaled by its own kWp


def test_east_west_sum_is_two_peaked_and_equals_parts():
    arrays = PvArrays((EAST, WEST))
    total = clear_sky_power_kw(arrays, DAY)
    expected = clear_sky_power_kw(EAST, DAY) + clear_sky_power_kw(WEST, DAY)
    assert total.name == "clearsky_kw"
    np.testing.assert_allclose(total.to_numpy(), expected.to_numpy())
    assert arrays.kwp == 7.0
    assert (arrays.latitude, arrays.longitude) == (45.0, 34.0)
    east, west = clear_sky_power_kw(EAST, DAY), clear_sky_power_kw(WEST, DAY)
    assert east.idxmax() < west.idxmax()  # the sum carries both the morning and evening shoulder
    assert total.max() < east.max() + west.max()


def test_plane_power_sums_and_keeps_name():
    ghi = pd.Series(np.where((DAY.hour > 5) & (DAY.hour < 19), 600.0, 0.0), index=DAY)
    dni, dhi = ghi * 0.7, ghi * 0.2
    total = plane_power_kw(PvArrays((EAST, WEST)), DAY, ghi, dni, dhi)
    expected = plane_power_kw(EAST, DAY, ghi, dni, dhi) + plane_power_kw(WEST, DAY, ghi, dni, dhi)
    assert total.name == "poa_kw"
    np.testing.assert_allclose(total.to_numpy(), expected.to_numpy())


def test_estimated_from_data_only_if_every_array_says_so():
    assert PvArrays((EAST, WEST)).estimated_from_data is False
    both = PvArrays((WEST, PvGeometry(45.0, 34.0, 30, 90, 1.0, estimated_from_data=True)))
    assert both.estimated_from_data is True


def test_validation():
    with pytest.raises(ValueError):
        PvArrays((EAST,))
    with pytest.raises(ValueError):
        PvArrays((EAST, PvGeometry(46.0, 34.0, 25, 270, 3.0)))
    with pytest.raises(ValueError):
        PvArrays((EAST, PvGeometry(45.0, 35.0, 25, 270, 3.0)))


def _frame(geometry, days=6):
    index = pd.date_range(datetime(2026, 6, 1, tzinfo=UTC), periods=days * 24, freq="h")
    clearsky = clear_sky_power_kw(geometry, index)
    return pd.DataFrame(
        {
            "pv_measured_kw": clearsky * 0.75,
            "poa_forecast_kw": clearsky.to_numpy() * 0.75,
            "cloud_cover_pct": 30.0,
            "temp_air_c": 20.0,
        },
        index=index,
    )


@needs_lightgbm
def test_bundle_roundtrip_with_arrays(tmp_path):
    arrays = PvArrays((EAST, WEST))
    bundle = PvQuantileBundle.fit(_frame(arrays), arrays, params=FAST_PARAMS)
    bundle.save(tmp_path)
    meta = json.loads((tmp_path / "bundle.json").read_text())
    assert meta["arrays"] == [json.loads(json.dumps(a.__dict__)) for a in arrays.arrays]
    assert meta["geometry"]["azimuth_deg"] == 90
    loaded = PvQuantileBundle.load(tmp_path)
    assert isinstance(loaded.geometry, PvArrays)
    assert loaded.geometry.arrays == arrays.arrays


@needs_lightgbm
def test_single_bundle_has_no_arrays_key_and_old_bundle_loads(tmp_path):
    bundle = PvQuantileBundle.fit(_frame(SOUTH), SOUTH, params=FAST_PARAMS)
    bundle.save(tmp_path)
    meta = json.loads((tmp_path / "bundle.json").read_text())
    assert "arrays" not in meta
    loaded = PvQuantileBundle.load(tmp_path)
    assert isinstance(loaded.geometry, PvGeometry) and loaded.geometry == SOUTH
    meta["arrays"] = [meta["geometry"]]  # a single-item list is still one plane
    (tmp_path / "bundle.json").write_text(json.dumps(meta))
    assert isinstance(PvQuantileBundle.load(tmp_path).geometry, PvGeometry)


@needs_lightgbm
def test_predict_clips_at_total_kwp():
    arrays = PvArrays((EAST, WEST))
    frame = _frame(arrays)
    bundle = PvQuantileBundle.fit(frame, arrays, params=FAST_PARAMS)
    bundle.calibration_offsets = {"p10": 50.0, "p90": 50.0}
    out = bundle.predict(frame)
    assert out.to_numpy().max() == pytest.approx(arrays.kwp)
