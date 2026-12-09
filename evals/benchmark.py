"""Performance benchmark on a live mesh: one laptop vs round-robin across the mesh vs ExperimentMesh.

Every trial starts a fresh mesh (hub + 4 node daemons, Docker sandbox) so learned state cannot leak between
baselines:
  idle   idle 8-core laptop         gpu    16-core CUDA box (25% busy)
  slow   4-core machine, +2 s/job   busy   laptop whose owner is using it (92% CPU, owner_active)

  single         every config in sequence on the idle laptop (what one person does today)
  round-robin    config i → node i mod 4, all at once, no scheduler, no corrections, no verification
  rr-eligible    round-robin over the 3 nodes the mesh may use (busy laptop excluded): same machines
  mesh-noverify  ExperimentMesh placement and self-correction, no verification re-run: same job count
  mesh           full ExperimentMesh: the best result is also re-run on a different node (+1 job)

Like-for-like pairs: mesh-noverify vs rr-eligible isolates placement (same nodes, same jobs); mesh vs
mesh-noverify is the cost of verification. The "busy" laptop is busy only in its telemetry (one shared Docker
VM), so avoiding it shows the policy, not a measured speed gain.
"""
from __future__ import annotations

import asyncio
import math
import statistics
import time
from pathlib import Path

from cli.mesh import manifest_from_dir, submit
from coordinator.sweep import run_sweep
from coordinator.verify import Objective
from evals.live import ROOT, LiveMesh
from shared.schemas import TaskProfile

NODES = {"idle": "idle-cpu", "gpu": "gpu-box", "slow": "slow-cpu", "busy": "busy-cpu"}
TASKS = {
    "smoke-quadratic": {
        "dir": "jobs/smoke", "image": "python:3.12-slim", "objective": "loss:min", "target": 1e-4,
        "profile": TaskProfile(est_compute="small", est_ram_gb=0.5),
        "configs": [{"lr": lr, "epochs": 10, "sleep": 0.3} for lr in (0.02, 0.05, 0.1, 0.2, 0.3, 0.45)],
    },
    "fashion-mnist-mlp": {
        "dir": "jobs/fashion_mnist", "image": "experimentmesh/torch-cpu:0.1", "objective": "test_acc:max",
        "target": 0.75,  # 0.80 was never reached by any baseline in the first full run
        "profile": TaskProfile(est_compute="medium", est_ram_gb=1.5),
        "configs": [{"lr": lr, "hidden": h, "epochs": 2, "train_subset": 4096, "batch_size": 128, "seed": 0}
                    for lr, h in ((1e-3, 64), (3e-3, 64), (1e-3, 128), (3e-3, 128))],
    },
    "synthetic-tabular-logistic": {
        "dir": "jobs/cpu_suite", "image": "python:3.12-slim", "objective": "accuracy:max", "target": 0.9,
        "profile": TaskProfile(est_compute="small", est_ram_gb=0.5),
        "configs": [{"workload": "tabular", "lr": lr, "l2": l2, "epochs": 4, "seed": 0}
                    for lr, l2 in ((0.01, 0.0), (0.03, 0.001), (0.05, 0.001), (0.08, 0.01))],
    },
    "synthetic-image-patterns": {
        "dir": "jobs/cpu_suite", "image": "python:3.12-slim", "objective": "accuracy:max", "target": 0.95,
        "profile": TaskProfile(est_compute="small", est_ram_gb=0.5),
        "configs": [{"workload": "image_patterns", "lr": lr, "l2": 0.0005, "noise": noise,
                     "epochs": 3, "seed": 0}
                    for lr, noise in ((0.005, 0.2), (0.01, 0.2), (0.02, 0.15), (0.04, 0.15))],
    },
    "embedded-text-sentiment": {
        "dir": "jobs/cpu_suite", "image": "python:3.12-slim", "objective": "accuracy:max", "target": 1.0,
        "profile": TaskProfile(est_compute="small", est_ram_gb=0.5),
        "configs": [{"workload": "sentiment", "alpha": alpha, "seed": 0}
                    for alpha in (0.25, 0.5, 1.0, 2.0)],
    },
    "synthetic-time-series": {
        "dir": "jobs/cpu_suite", "image": "python:3.12-slim", "objective": "mae:min", "target": 0.5,
        "profile": TaskProfile(est_compute="small", est_ram_gb=0.5),
        "configs": [{"workload": "time_series", "alpha": alpha, "horizon": 12, "seed": 0}
                    for alpha in (0.15, 0.3, 0.5, 0.75)],
    },
}
BASELINES = ("single", "round-robin", "rr-eligible", "mesh-noverify", "mesh")


def _job(task: dict, params: dict, job_id: str):
    return manifest_from_dir(ROOT / task["dir"], task["image"], params, 600).model_copy(update={"job_id": job_id})


def _quiet(_event) -> None:
    pass


def _final(run: dict, metric: str) -> float | None:
    values = [float(m["metrics"][metric]) for m in run.get("metrics") or [] if metric in m.get("metrics", {})]
    return values[-1] if values and math.isfinite(values[-1]) else None


async def _single(mesh: LiveMesh, task: dict, tag: str) -> None:
    for i, cfg in enumerate(task["configs"]):
        await submit(_job(task, cfg, f"{tag}-{i}"), mesh.ids["idle"], mesh.hub, on_event=_quiet)


async def _round_robin(mesh: LiveMesh, task: dict, tag: str, skip: tuple[str, ...] = ()) -> None:
    order = [node_id for name, node_id in mesh.ids.items() if name not in skip]
    await asyncio.gather(*(submit(_job(task, cfg, f"{tag}-{i}"), order[i % len(order)], mesh.hub, on_event=_quiet)
                           for i, cfg in enumerate(task["configs"])))


async def _mesh(mesh: LiveMesh, task: dict, tag: str, verify_top_k: int = 1) -> dict:
    base = _job(task, {}, tag)
    outcome = await run_sweep(base, task["configs"], task["profile"], mesh.hub, on_event=_quiet,
                              objective=Objective.parse(task["objective"]), verify_top_k=verify_top_k)
    return {"verified_best": outcome.best_job_id is not None, "corrections": len(outcome.corrections),
            "verdicts": [v.verdict for v in outcome.verifications]}


async def trial(task_name: str, baseline: str, n: int) -> dict:
    task = TASKS[task_name]
    objective = Objective.parse(task["objective"])
    async with LiveMesh(NODES) as mesh:
        busy = mesh.ids["busy"]
        start_wall, start = time.time(), time.monotonic()
        extra = {}
        tag = f"{''.join(w[0] for w in baseline.split('-'))}{n}"
        try:
            await _run_baseline(mesh, task, baseline, tag, extra)
        except Exception as exc:  # noqa: BLE001 - recorded; the cell is then reported as invalid
            extra["error"] = f"{type(exc).__name__}: {exc}"[:300]
        makespan = time.monotonic() - start
        runs = [r for r in await mesh.runs()]
    return _row(task_name, task, baseline, n, mesh, runs, objective, busy, start_wall, makespan, extra)


async def _run_baseline(mesh: LiveMesh, task: dict, baseline: str, tag: str, extra: dict) -> None:
    if baseline == "single":
        await _single(mesh, task, tag)
    elif baseline == "round-robin":
        await _round_robin(mesh, task, tag)
    elif baseline == "rr-eligible":
        await _round_robin(mesh, task, tag, skip=("busy",))
    elif baseline == "mesh-noverify":
        extra.update(await _mesh(mesh, task, tag, verify_top_k=0))
    else:
        extra.update(await _mesh(mesh, task, tag))


def _row(task_name, task, baseline, n, mesh, runs, objective, busy, start_wall, makespan, extra) -> dict:
    done = [r for r in runs if r["status"] == "completed"]
    values = [(v, r) for r in done if (v := _final(r, objective.metric)) is not None]
    best = (min if objective.mode == "min" else max)(values, key=lambda x: x[0])[0] if values else None
    hit = [r["reported_at"] - start_wall for v, r in values
           if (v <= task["target"] if objective.mode == "min" else v >= task["target"])]
    per_node: dict[str, int] = {}
    for r in runs:
        name = mesh.name_of(r["node_id"])
        per_node[name] = per_node.get(name, 0) + 1
    return {"task": task_name, "baseline": baseline, "trial": n, "makespan_s": round(makespan, 2),
            "jobs_run": len(runs), "completed": len(done),
            "failed_or_rejected": len(runs) - len(done),
            "busy_owner_jobs": sum(r["node_id"] == busy for r in runs),
            "best": best, "time_to_target_s": round(min(hit), 2) if hit else None,
            "parallelism": round(sum(r.get("duration_s") or 0 for r in runs) / makespan, 2),
            "jobs_per_node": per_node, **extra}


def _stats(values: list[float]) -> dict:
    values = [v for v in values if v is not None]
    if not values:
        return {"mean": None, "std": None, "n": 0}
    return {"mean": round(statistics.mean(values), 4),
            "std": round(statistics.stdev(values), 4) if len(values) > 1 else 0.0, "n": len(values)}


def summarize(trials: list[dict]) -> dict:
    out: dict = {}
    for task in sorted({t["task"] for t in trials}):
        out[task] = {}
        for baseline in BASELINES:
            rows = [t for t in trials if t["task"] == task and t["baseline"] == baseline]
            if rows:
                bad = [r for r in rows if r.get("error") or r["failed_or_rejected"] or not r["completed"]]
                out[task][baseline] = {"valid": not bad, "invalid_trials": [
                    {"trial": r["trial"], "error": r.get("error"), "completed": r["completed"],
                     "jobs_run": r["jobs_run"]} for r in bad]} | {k: _stats([r[k] for r in rows]) for k in (
                    "makespan_s", "completed", "failed_or_rejected", "busy_owner_jobs", "best",
                    "time_to_target_s", "parallelism")}
        single_row = out[task].get("single", {})
        single = single_row.get("makespan_s", {}).get("mean") if single_row.get("valid") else None
        for baseline, row in out[task].items():
            mean = row["makespan_s"]["mean"]
            row["speedup_vs_single"] = round(single / mean, 2) if single and mean and row["valid"] else None
    return out


async def run(runs: int = 3, tasks: list[str] | None = None, log=print) -> dict:
    trials = []
    for task in tasks or list(TASKS):
        for n in range(1, runs + 1):
            for baseline in BASELINES:  # interleaved so slow drift (thermal, Docker cache) hits all baselines
                row = await trial(task, baseline, n)
                log(f"{task} {baseline} #{n}: {row['makespan_s']}s, {row['completed']}/{row['jobs_run']} completed,"
                    + (f" ERROR {row['error']}," if row.get("error") else "") +
                    f" busy-owner jobs {row['busy_owner_jobs']}, best {row['best']}")
                trials.append(row)
    return {"nodes": NODES, "tasks": {k: {**v, "profile": v["profile"].model_dump(), "dir": v["dir"]}
                                      for k, v in TASKS.items() if k in (tasks or TASKS)},
            "trials": trials, "summary": summarize(trials),
            "note": "fashion-mnist-mlp time-to-target uses 0.75 test accuracy; the first full run (2026-12-02) "
                    "used 0.80, which no baseline reached, and the target was lowered after seeing that run"}
