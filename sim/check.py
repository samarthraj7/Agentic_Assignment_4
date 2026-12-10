"""Run a scenario as a check: real hub + node daemons + Docker, one sweep, then PASS/FAIL per expected behaviour
and the scenario's required metrics.

    python -m sim.mesh_sim sim/scenarios/resilience.yaml --check
    python -m sim.check sim/scenarios/resilience.yaml --output evals/results/resilience.json

Exit code 0 only if every expected behaviour was observed and every configuration finished.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

from cli.mesh import manifest_from_dir
from coordinator.sweep import run_sweep
from evals.live import ROOT, LiveMesh, environment
from shared.schemas import TaskProfile

# How each simulated behaviour shows up in the results of a real sweep.
SIGNS = {
    "crash": lambda runs, name: any("simulated crash" in (r.reason or "") for r in runs[name]),
    "sleeps-at-40%": lambda runs, name: any("sleep at 40%" in (r.reason or "") for r in runs[name]),
    "offline-then-back": lambda runs, name: (any("offline-then-back" in (r.reason or "") for r in runs[name])
                                             and any(r.status == "completed" for r in runs[name])),
    "slow": lambda runs, name: any(r.status == "completed" for r in runs[name]),
}


async def run_check(scenario: Path, configs: int = 8) -> dict:
    raw = yaml.safe_load(scenario.read_text())
    expect = raw.get("expect") or {}
    nodes = {n["name"]: Path(n["profile"]).stem for n in raw["nodes"]}
    behaviour = {n["name"]: json.loads((scenario.parent / n["profile"]).read_text()).get("behavior", "healthy")
                 for n in raw["nodes"]}
    job = manifest_from_dir(ROOT / "jobs/smoke", "python:3.12-slim", {}, 120)
    grid = [{"lr": round(0.05 * (i + 1), 2), "epochs": 6, "sleep": 0.2} for i in range(configs)]
    started = time.monotonic()
    async with LiveMesh(nodes) as mesh:
        outcome = await run_sweep(job, grid, TaskProfile(est_compute="small"), mesh.hub,
                                  on_event=lambda _e: None, verify_top_k=0)
        names = {node_id: name for name, node_id in mesh.ids.items()}
    duration = round(time.monotonic() - started, 2)
    runs = {name: [] for name in nodes}
    for run in outcome.runs:
        runs.setdefault(names.get(run.node_id, run.node_id), []).append(run)
    retry_of = {c.retry_job_id: c.original_job_id for c in outcome.corrections}

    def root(job_id):
        return root(retry_of[job_id]) if job_id in retry_of else job_id
    originals = {a.job_id for a in outcome.assignments}
    finished = {root(r.job_id) for r in outcome.runs if r.status == "completed"} & originals
    metrics = {
        "completed_jobs": len(finished),
        "failed_jobs": sum(r.status != "completed" for r in outcome.runs),
        "recovered_jobs": sum(1 for c in outcome.corrections if c.kind == "reassign"
                              and any(r.job_id == c.retry_job_id and r.status == "completed" for r in outcome.runs)),
        "duration_s": duration,
        "configurations": len(grid),
    }
    checks = []
    for wanted in expect.get("behaviors", []):
        holders = [n for n, b in behaviour.items() if b == wanted]
        seen = any(SIGNS[wanted](runs, n) for n in holders)
        checks.append({"check": f"behaviour {wanted}", "pass": seen,
                       "detail": f"{', '.join(holders)}: " + ("observed" if seen else "not observed in this sweep")})
    for name in expect.get("required_metrics", []):
        checks.append({"check": f"metric {name}", "pass": name in metrics, "detail": str(metrics.get(name))})
    checks.append({"check": "every configuration finished", "pass": len(finished) == len(grid),
                   "detail": f"{len(finished)}/{len(grid)}"})
    return {"scenario": str(scenario), "generated_at": datetime.now(timezone.utc).isoformat(),
            "environment": environment(), "metrics": metrics, "checks": checks,
            "pass": all(c["pass"] for c in checks),
            "per_node": {n: [{"job_id": r.job_id, "status": r.status, "reason": r.reason} for r in rs]
                         for n, rs in runs.items()}}


def print_report(result: dict) -> None:
    print(f"\nScenario {result['scenario']}")
    for c in result["checks"]:
        print(f"  {'PASS' if c['pass'] else 'FAIL'}  {c['check']:<34} {c['detail']}")
    print("  metrics: " + ", ".join(f"{k}={v}" for k, v in result["metrics"].items()))
    print(f"  overall: {'PASS' if result['pass'] else 'FAIL'}\n")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="sim.check")
    parser.add_argument("scenario", type=Path)
    parser.add_argument("--configs", type=int, default=8)
    parser.add_argument("--output", type=Path, default=None, help="also write the result as JSON")
    args = parser.parse_args(argv)
    logging.disable(logging.WARNING)
    os.environ.setdefault("MESH_TELEMETRY_INTERVAL", "1")
    result = asyncio.run(run_check(args.scenario.resolve(), args.configs))
    print_report(result)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2, default=str) + "\n")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
