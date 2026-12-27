"""Run the whole Milestone 2 pipeline: bronze -> sync -> silver -> gold.

Usage (from the project folder):
    python src/run_pipeline.py              fresh run (empties the lake first)
    python src/run_pipeline.py --keep-lake  keep existing lake data (shows idempotency)
    python src/run_pipeline.py --load-mysql also load the gold tables into MySQL (Milestone 3)

This script plays the role of Azure Data Factory: it runs the steps in order,
times them, stops if one fails, and records the run in lake/run_log.csv.
"""
from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import build_gold, ingest_bronze, sync_simulator, transform_silver  # noqa: E402
from src.common import get_logger, lake_paths, new_run_id, utc_now  # noqa: E402

log = get_logger("pipeline")


def empty_lake(lake_dir: Path | None = None) -> None:
    z = lake_paths(lake_dir)
    for zone in ("bronze", "silver", "gold", "quarantine"):
        for item in z[zone].iterdir():
            if item.name == ".gitkeep":
                continue
            shutil.rmtree(item) if item.is_dir() else item.unlink()


def run(lake_dir: Path | None = None, fresh: bool = True, load_mysql: bool = False) -> dict:
    z = lake_paths(lake_dir)
    run_id = new_run_id()
    if fresh:
        empty_lake(lake_dir)
    log.info("=== pipeline run %s started (fresh=%s) ===", run_id, fresh)
    steps = [
        ("1 ingest batch sources to bronze", lambda: ingest_bronze.ingest(run_id, lake_dir)),
        ("2 offline sync of mobile prices", lambda: sync_simulator.simulate(lake_dir)),
        ("3 validate and clean to silver", lambda: transform_silver.transform(run_id, lake_dir)),
        ("4 build gold star schema", lambda: build_gold.build(lake_dir)),
    ]
    if load_mysql:
        from src import load_mysql as loader
        steps.append(("5 load MySQL warehouse", lambda: loader.load(lake_dir)))
    results, timings, status = {}, [], "succeeded"
    for name, fn in steps:
        t0 = time.perf_counter()
        try:
            results[name] = fn()
        except Exception as exc:          # stop the pipeline and record the failure
            status = f"failed at '{name}': {exc}"
            log.error(status)
            timings.append((name, round(time.perf_counter() - t0, 2)))
            break
        timings.append((name, round(time.perf_counter() - t0, 2)))
        log.info("step '%s' finished in %.2f s", name, timings[-1][1])

    run_log = z["root"] / "run_log.csv"
    pd.DataFrame([dict(run_id=run_id, finished_at=utc_now(), status=status,
                       seconds=sum(t for _, t in timings),
                       steps="; ".join(f"{n} ({t}s)" for n, t in timings))]
                 ).to_csv(run_log, mode="a", header=not run_log.exists(), index=False)
    log.info("=== pipeline run %s %s ===", run_id, status)
    if status != "succeeded":
        raise SystemExit(1)

    print("\nDATA-QUALITY SUMMARY")
    print(results["3 validate and clean to silver"].drop(columns="run_id").to_string(index=False))
    sync = results["2 offline sync of mobile prices"]
    print("\nOFFLINE SYNC SUMMARY  (captured=%d, stored=%d, duplicates rejected=%d, still pending=%d)"
          % (sync.attrs["total_captured"], sync.attrs["stored"], sync.attrs["duplicates_rejected"],
             sync.attrs["still_pending"]))
    print(sync.to_string(index=False))
    return results


if __name__ == "__main__":
    run(fresh="--keep-lake" not in sys.argv, load_mysql="--load-mysql" in sys.argv)
