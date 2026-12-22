"""Optional per-array PV models. Only complete, independently scored sums compete."""

import hashlib
import json
import threading

import data_store
import learning
import numpy as np
import pandas as pd
import shading

from emhass.pv_quantiles import PvQuantileBundle

_WORKER = threading.Lock()


def scope(opts, inverter_set):
    arrays = shading.arrays(opts)
    ids = [a.get("mppt") for a in arrays]
    if len(ids) < 2 or not all(ids) or len(set(ids)) != len(ids):
        return None
    identity = [
        "operating-days-v1",
        opts["time_zone"],
        opts["latitude"],
        opts["longitude"],
        inverter_set,
        opts.get("entity_pv_power"),
        [
            (a["mppt"], float(a["kwp"]), float(a["tilt_deg"]), float(a["azimuth_deg"]))
            for a in arrays
        ],
    ]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:20]


def train(folder, site, audit, weather):
    import pipeline
    import retrain

    arrays = shading.arrays(site)
    ids = [a["mppt"] for a in arrays]
    for entity in ids:
        attrs = pipeline.ha_get(f"/api/states/{entity}", timeout=5)["attributes"]
        if attrs.get("unit_of_measurement") not in {"W", "kW"}:
            raise ValueError("MPPT power sensor required")
    end = audit.index[-1] + pd.Timedelta(hours=1)
    audit = audit.loc[audit.index >= end - pd.Timedelta(days=365)]
    stats = pipeline.fetch_statistics(audit.index[0], end, ids)
    power = shading.hourly_power(stats, ids, audit.index, pipeline._stat_hour)
    total = audit.pv_measured_kw
    valid = power.ge(0).all(axis=1) & ((power.sum(axis=1) - total).abs() <= 0.1 + 0.1 * total)
    exact = (
        valid
        & learning.pv_target_mask(audit)
        & ~pipeline.pv_sink_limited_mask(audit, site.get("max_charge_kw"))
    )
    # Use raw complete sums for the station check. An idle input should
    # not erase useful history on the other inverters.
    power, _ = shading.operating_power(site, power.where(valid))
    if power.loc[exact].count().min() < 48 or not power.loc[exact].gt(0).any().all():
        raise ValueError("Insufficient matched MPPT history")
    folder.mkdir(parents=True, exist_ok=True)
    for i, array in enumerate(arrays):
        # Battery/grid filters and curtailment evidence remain station-wide.
        part = audit.assign(pv_measured_kw=power[array["mppt"]])
        params = dict(
            site,
            extra_pv_arrays=[],
            panel_kwp=array["kwp"],
            panel_tilt_deg=array["tilt_deg"],
            panel_azimuth_deg=array["azimuth_deg"],
        )
        retrain._fit_pv(folder / str(i), part, params, weather)


def schedule(root, key, site, audit, weather):
    """Fit outside the planning thread. Mark the set ready only after every fit."""

    def work():
        try:
            data_store.write_json(root / "mppt.json", {"status": "training", "key": key})
            train(root / ("mppt_" + key), site, audit, weather)
            data_store.write_json(root / "mppt.json", {"status": "ready", "key": key})
        except Exception as exc:
            print(f"MPPT fit skipped: {exc}", flush=True)
            data_store.write_json(root / "mppt.json", {"status": "failed", "key": key})
        finally:
            _WORKER.release()

    if _WORKER.acquire(blocking=False):
        try:
            threading.Thread(target=work, name="mppt-fit", daemon=True).start()
        except RuntimeError:
            _WORKER.release()


def predict(root, key, count, weather, starts):
    """Missing or damaged models must not interrupt the station forecast."""
    import pipeline

    try:
        state = data_store.read_json(root / "mppt.json")
        if state.get("key") != key or state.get("status") != "ready":
            return None
        total = np.zeros(len(starts))
        for i in range(count):
            model = PvQuantileBundle.load(root / ("mppt_" + key) / str(i))
            frame = pipeline.pv_weather_frame(model.geometry, weather, starts)
            if frame.poa_forecast_kw.isna().any():
                return None
            curve = model.predict(frame).pv_p50_kw.to_numpy()
            if not np.isfinite(curve).all() or (curve < 0).any():
                return None
            total += curve
        return total.tolist()
    except FileNotFoundError:
        return None
    except Exception as exc:
        print(f"MPPT forecast skipped: {exc}", flush=True)
        return None
