"""Measure verified-memory warm start on a real local mesh.

The benchmark creates a cross-node-verified winner, stores the durable plan record used by the web app,
retrieves it through ``WebPlanner._warm_start``, and compares one cold-default job with one warm-started job
on the same node. This measures early quality at a one-job budget, not total parallel sweep speed.
"""
from __future__ import annotations

from cli.mesh import manifest_from_dir, submit
from coordinator.sweep import run_sweep
from coordinator.verify import Objective
from coordinator.web_planner import WebPlanner
from evals.live import ROOT, LiveMesh
from hub.ledger import SqliteLedger
from shared.schemas import TaskProfile


def _last_loss(run: dict) -> float:
    values = [float(item["metrics"]["loss"]) for item in run.get("metrics", []) if "loss" in item.get("metrics", {})]
    if not values:
        raise RuntimeError("warm-start benchmark produced no loss metric")
    return values[-1]


async def run() -> dict:
    configs = [{"lr": lr, "epochs": 10, "sleep": 0} for lr in (0.05, 0.1, 0.2)]
    base = manifest_from_dir(ROOT / "jobs/smoke", "python:3.12-slim", {}, 120)
    async with LiveMesh({"idle": "idle-cpu", "peer": "gpu-box"}) as mesh:
        outcome = await run_sweep(base, configs, TaskProfile(est_compute="small", est_ram_gb=0.5), mesh.hub,
                                  on_event=lambda _event: None, objective=Objective.parse("loss:min"))
        if not outcome.best_job_id:
            raise RuntimeError("prior sweep did not produce a cross-node-verified winner")
        assignment = next(item for item in outcome.assignments if item.job_id == outcome.best_job_id)
        ledger = SqliteLedger(str(mesh.tmp / "warm-start.db"))
        ledger.upsert_plan("verified-prior", {
            "thread_id": "verified-prior", "job_name": "smoke", "status": "completed",
            "outcome": outcome.model_dump(),
        })
        remembered = WebPlanner(ledger, hub=mesh.hub)._warm_start("smoke")
        if remembered != assignment.params:
            raise RuntimeError("web planner did not retrieve the verified winner")

        cold_params = {"lr": 0.05, "epochs": 10, "sleep": 0}
        warm_params = {**remembered, "epochs": 10, "sleep": 0}
        cold = await submit(base.model_copy(update={"job_id": "warm-cold", "params": cold_params}),
                            mesh.ids["idle"], mesh.hub, on_event=lambda _event: None)
        warm = await submit(base.model_copy(update={"job_id": "warm-memory", "params": warm_params}),
                            mesh.ids["idle"], mesh.hub, on_event=lambda _event: None)
        cold_loss, warm_loss = _last_loss(cold), _last_loss(warm)
        return {
            "method": "one-job budget on the same node after a real cross-node-verified prior sweep",
            "prior_sweep_id": outcome.sweep_id, "prior_verified": True,
            "cold": {"params": cold_params, "loss": cold_loss, "duration_s": cold.get("duration_s")},
            "warm": {"params": warm_params, "loss": warm_loss, "duration_s": warm.get("duration_s")},
            "loss_reduction_fraction": round((cold_loss - warm_loss) / cold_loss, 6) if cold_loss else None,
            "warm_start_better": warm_loss < cold_loss,
            "scope": "early result quality; this does not claim a reduction in total parallel sweep makespan",
        }
