"""Replay diagnostics with embedded or separately supplied HA hourly statistics (watts)."""

import argparse
import gzip
import json
import sys
import zipfile
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "src")]
import discovery  # noqa: E402
import pipeline  # noqa: E402
import shading  # noqa: E402


def load_site(archive, split):
    with zipfile.ZipFile(archive) as z:
        opts = discovery.effective(
            json.loads(z.read("data/options.json")),
            None,
            json.loads(z.read("data/ha_location.json")) if "data/ha_location.json" in z.namelist() else None,
        )
        with gzip.GzipFile(fileobj=z.open("data/hourly_audit.jsonl.gz")) as stream:
            audit = pd.read_json(stream, lines=True)
    audit.index = pd.to_datetime(audit.start_utc, utc=True, format="mixed")
    if split:
        if opts.get("extra_pv_arrays"):
            raise ValueError("Equal split requires a single plane")
        opts["panel_kwp"] /= 2
        opts.update(panel_name="PV1", panel_mppt=split[0])
        opts["extra_pv_arrays"] = [dict(shading.arrays(opts)[0], name="PV2", mppt=split[1])]
    return opts, pipeline.clear_false_curtailment(audit).sort_index()


def replay(archive, statistics, split):
    opts, audit = load_site(archive, split)
    if statistics:
        stats = json.loads(Path(statistics).read_text())
    else:
        with zipfile.ZipFile(archive) as z:
            stats = json.loads(z.read("mppt_hourly_w.json"))
    return shading.analyze(opts, audit, stats, pipeline._stat_hour)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive")
    parser.add_argument("statistics", nargs="?")
    parser.add_argument("--equal-split", nargs=2, metavar=("PV1", "PV2"))
    args = parser.parse_args()
    print(json.dumps(replay(args.archive, args.statistics, args.equal_split), ensure_ascii=False))
