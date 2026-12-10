"""Is a second sweep faster once the mesh remembers each laptop's speed?

Fresh mesh (idle, gpu, slow profiles; the slow node's extra time is seen by the hub's clock), the same 6-config
sweep twice. Sweep 1 starts with no performance memory; sweep 2 uses the throughput learned from sweep 1. Reports
makespan, time to target and jobs sent to the slow node, per repetition. Whatever the result, it is reported.

    python -m evals.second_sweep --runs 3
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

from cli.mesh import manifest_from_dir
from coordinator.sweep import run_sweep
from coordinator.verify import Objective
from evals.live import ROOT, LiveMesh, environment
from shared.schemas import TaskProfile

CONFIGS = [{"lr": lr, "epochs": 8, "sleep": 0.15} for lr in (0.05, 0.1, 0.15, 0.2, 0.3, 0.4)]
TARGET = 1e-3


async def _sweep(mesh: LiveMesh, tag: str) -> dict:
    job = manifest_from_dir(ROOT / "jobs/smoke", "python:3.12-slim", {}, 120).model_copy(update={"job_id": tag})
    started_wall, started = time.time(), time.monotonic()
    out = await run_sweep(job, CONFIGS, TaskProfile(est_compute="small", est_ram_gb=0.5), mesh.hub,
                          on_event=lambda _e: None, objective=Objective.parse("loss:min"), verify_top_k=0)
    makespan = time.monotonic() - started
    runs = await mesh.runs()
    mine = [r for r in runs if r["job_id"].startswith(out.sweep_id)]
    hits = [r["reported_at"] - started_wall for r in mine if r["status"] == "completed" and r.get("metrics")
            and float(r["metrics"][-1]["metrics"]["loss"]) <= TARGET]
    slow = mesh.ids["slow"]
    return {"makespan_s": round(makespan, 3), "time_to_target_s": round(min(hits), 3) if hits else None,
            "jobs_on_slow_node": sum(a.node_id == slow for a in out.assignments)}


async def trial() -> dict:
    async with LiveMesh({"idle": "idle-cpu", "gpu": "gpu-box", "slow": "slow-cpu"}) as mesh:
        first = await _sweep(mesh, "first")
        second = await _sweep(mesh, "second")
    return {"first": first, "second": second}


def _mean_std(xs):
    xs = [x for x in xs if x is not None]
    return {"mean": round(statistics.mean(xs), 3), "std": round(statistics.stdev(xs), 3) if len(xs) > 1 else 0.0,
            "n": len(xs)} if xs else {"mean": None, "std": None, "n": 0}


async def run(runs: int) -> dict:
    trials = [await trial() for _ in range(runs)]
    summary = {which: {k: _mean_std([t[which][k] for t in trials])
                       for k in ("makespan_s", "time_to_target_s", "jobs_on_slow_node")}
               for which in ("first", "second")}
    diff = [t["first"]["makespan_s"] - t["second"]["makespan_s"] for t in trials]
    return {"generated_at": datetime.now(timezone.utc).isoformat(), "environment": environment(), "runs": runs,
            "method": "same 6-config sweep twice on one fresh mesh per repetition; sweep 2 uses throughput learned "
                      "from sweep 1 (hub-measured); no verification re-run in either",
            "trials": trials, "summary": summary,
            "second_minus_first_makespan_s": _mean_std([-d for d in diff])}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--output", type=Path, default=Path("evals/results/second_sweep.json"))
    args = parser.parse_args(argv)
    logging.disable(logging.WARNING)
    os.environ.setdefault("MESH_TELEMETRY_INTERVAL", "1")
    result = asyncio.run(run(args.runs))
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    for which in ("first", "second"):
        s = result["summary"][which]
        print(f"{which:>6} sweep: makespan {s['makespan_s']['mean']} ± {s['makespan_s']['std']} s, "
              f"time to target {s['time_to_target_s']['mean']} s, jobs on slow node {s['jobs_on_slow_node']['mean']}")
    d = result["second_minus_first_makespan_s"]
    print(f"second - first makespan: {d['mean']} ± {d['std']} s (n={d['n']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
