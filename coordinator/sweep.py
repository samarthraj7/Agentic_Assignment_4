"""Coordinator: plan assignments, dispatch A2A jobs concurrently, adapt (self-correct), verify, collect."""
from __future__ import annotations

import asyncio
import math
import time
import uuid
from collections.abc import Callable
from typing import Literal

import httpx
from pydantic import BaseModel, Field

from coordinator.adapt import LOAD_PREFIX, LOST_PREFIX, DivergenceMonitor, is_node_lost, lower_lr, propose_widening
from coordinator.scheduler import choose_node, choose_nodes_for_sweep
from coordinator.verify import Objective, VerificationResult, rank, verify_run
from shared.schemas import JobManifest, RunResult, TaskProfile

EventFn = Callable[[str], None]


class SweepAssignment(BaseModel):
    job_id: str
    node_id: str | None
    node_name: str | None
    params: dict[str, float | int | str | bool]
    fit_score: float = 0.0
    reason: str = ""


class SweepOutcome(BaseModel):
    sweep_id: str
    status: str
    assignments: list[SweepAssignment] = Field(default_factory=list)
    runs: list[RunResult] = Field(default_factory=list)
    corrections: list["CorrectionEvent"] = Field(default_factory=list)
    objective: Objective | None = None
    verifications: list[VerificationResult] = Field(default_factory=list)
    best_job_id: str | None = None  # best result that reproduced on independent hardware


class CorrectionEvent(BaseModel):
    kind: Literal["downsize", "reassign", "rebalance", "diverged", "widen"] = "downsize"
    original_job_id: str
    retry_job_id: str
    node_id: str
    reason: str
    original_params: dict[str, float | int | str | bool]
    corrected_params: dict[str, float | int | str | bool]


class JobSecondsBudget:
    """Conservative sweep-wide ceiling that reserves each dispatch's full timeout."""
    def __init__(self, limit: int | None):
        self.limit = limit
        self.reserved = 0
        self._lock = asyncio.Lock()

    async def reserve(self, seconds: int) -> bool:
        if self.limit is None:
            return True
        async with self._lock:
            if self.reserved + seconds > self.limit:
                return False
            self.reserved += seconds
            return True


def _json_safe(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    return value


class DashboardReporter:
    """Best-effort structured event publisher; dashboard failure never stops an experiment."""
    def __init__(self, hub: str, sweep_id: str):
        self.base = hub.rstrip("/")
        self.sweep_id = sweep_id
        from cli.mesh import hub_headers
        self.client = httpx.AsyncClient(timeout=5, headers=hub_headers())

    async def _post(self, suffix: str, payload: dict) -> None:
        try:
            response = await self.client.post(
                f"{self.base}/sweeps/{self.sweep_id}{suffix}", json=_json_safe(payload))
            response.raise_for_status()
        except (httpx.HTTPError, TypeError, ValueError):
            pass

    async def save(self, payload: dict) -> None:
        await self._post("", payload)

    async def event(self, payload: dict) -> None:
        await self._post("/events", payload)

    async def close(self) -> None:
        await self.client.aclose()


async def _get_nodes(hub: str) -> list[dict]:
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.get(f"{hub.rstrip('/')}/nodes")
        response.raise_for_status()
        return response.json()


def plan_sweep(sweep_id: str, configs: list[dict], task: TaskProfile,
               nodes: list[dict], start: int = 1) -> list[SweepAssignment]:
    decisions = choose_nodes_for_sweep([task] * len(configs), nodes)
    assignments: list[SweepAssignment] = []
    for index, (params, decision) in enumerate(zip(configs, decisions, strict=True), start=start):
        winner = next((c for c in decision.candidates if c.node_id == decision.selected_node_id), None)
        if winner:
            reason = (f"score={winner.score:g} from speed={winner.speed:g}, "
                      f"availability={winner.availability:g}, reliability={winner.reliability:g}; "
                      f"{'; '.join(winner.reasons)}")
        else:
            rejected = [f"{c.name}: {', '.join(c.reasons)}" for c in decision.candidates]
            reason = "; ".join(rejected) or "no registered nodes"
        assignments.append(SweepAssignment(
            job_id=f"{sweep_id}-{index:02d}",
            node_id=decision.selected_node_id,
            node_name=decision.selected_node_name,
            params=params,
            fit_score=winner.score if winner else 0.0,
            reason=reason,
        ))
    return assignments


async def run_sweep(base_job: JobManifest, configs: list[dict], task: TaskProfile,
                    hub: str, on_event: EventFn = print, objective: Objective | None = None,
                    verify_top_k: int = 1, rel_tol: float = 0.05, max_rounds: int = 1,
                    divergence_factor: float = 5.0, search_keys: list[str] | None = None,
                    job_seconds_budget: int | None = 3600) -> SweepOutcome:
    """Plan → dispatch → monitor/adapt → (widen and repeat) → cross-node verify.

    Self-correction branches, each recorded as a CorrectionEvent and shown on the dashboard:
      downsize  Guardian says the batch is too big for the node → retry with its suggested params
      reassign  the node vanished mid-run (lid closed, crash) → re-run on another eligible node
      diverged  loss went NaN or blew up → abort mid-run (A2A cancel) and retry with half the lr
      widen     best config sits at the edge of the searched range → another round one step beyond it
    """
    if not configs:
        raise ValueError("a sweep requires at least one configuration")
    objective = objective or Objective()
    sweep_id = uuid.uuid4().hex[:8]
    nodes = await _get_nodes(hub)
    assignments = plan_sweep(sweep_id, configs, task, nodes)
    reporter = DashboardReporter(hub, sweep_id)
    budget = JobSecondsBudget(job_seconds_budget)
    await reporter.save({
        "sweep_id": sweep_id, "status": "running", "task_profile": task.model_dump(),
        "assignments": [assignment.model_dump() for assignment in assignments],
        "created_at": time.time(),
    })
    await reporter.event({"type": "sweep-start", "status": "running",
                          "assignments": [assignment.model_dump() for assignment in assignments]})

    # Lazy import avoids coupling the pure planning module to the CLI at import time.
    from cli.mesh import submit

    corrections: list[CorrectionEvent] = []
    params_by_job: dict[str, dict] = {}  # final params actually run, including corrected retries
    monitor_on = objective.mode == "min"  # divergence = a minimised metric blowing up

    async def send_attempt(job: JobManifest, assignment: SweepAssignment, monitor: bool = False) -> RunResult:
        if not await budget.reserve(job.timeout_s):
            result = RunResult(job_id=job.job_id, node_id=assignment.node_id or "", status="rejected",
                               reason=(f"sweep job-seconds budget exhausted: reserving {job.timeout_s}s would "
                                       f"exceed {budget.limit}s (already reserved {budget.reserved}s)"))
            await reporter.event({"type": "result", "job_id": job.job_id,
                                  "node_id": assignment.node_id or "", "run": result.model_dump()})
            return result
        params_by_job[job.job_id] = job.params
        watch = DivergenceMonitor(objective.metric, divergence_factor) if monitor and monitor_on else None
        load = {"reason": None}
        stop_load_watch = asyncio.Event()

        async def watch_load() -> None:
            while not stop_load_watch.is_set():
                try:
                    listed = await _get_nodes(hub)
                    node = next((item for item in listed if item["node_id"] == assignment.node_id), None)
                    telemetry = (node or {}).get("telemetry") or {}
                    if node is None or not node.get("online"):
                        load["reason"] = f"{LOAD_PREFIX} node went offline"
                        return
                    if telemetry.get("paused"):
                        load["reason"] = f"{LOAD_PREFIX} owner paused the node"
                        return
                    if telemetry.get("owner_active"):
                        load["reason"] = f"{LOAD_PREFIX} owner became active"
                        return
                    if float(telemetry.get("cpu_percent", 0)) >= 95:
                        load["reason"] = f"{LOAD_PREFIX} CPU reached {float(telemetry['cpu_percent']):g}%"
                        return
                except (httpx.HTTPError, KeyError, TypeError, ValueError):
                    pass
                try:
                    await asyncio.wait_for(stop_load_watch.wait(), timeout=0.5)
                except TimeoutError:
                    pass

        load_task = asyncio.create_task(watch_load()) if monitor else None

        def abort_reason(step: int, metrics: dict[str, float]) -> str | None:
            return load["reason"] or (watch.check(step, metrics) if watch else None)

        try:
            result = await submit(
                job, assignment.node_id, hub,
                on_event=lambda event: on_event(f"[{job.job_id}@{assignment.node_name}] {event}"),
                on_update=lambda update: reporter.event({**update, "node_name": assignment.node_name}),
                abort_if=abort_reason if monitor else None,
            )
            if result:
                return RunResult.model_validate(result)
            return RunResult(job_id=job.job_id, node_id=assignment.node_id or "", status="failed",
                             reason=f"{LOST_PREFIX} stream ended without a RunResult")
        except Exception as exc:
            return RunResult(job_id=job.job_id, node_id=assignment.node_id or "", status="failed",
                             reason=f"{LOST_PREFIX} dispatch failed: {type(exc).__name__}: {exc}")
        finally:
            stop_load_watch.set()
            if load_task:
                await load_task

    async def correct(kind: str, job: JobManifest, assignment: SweepAssignment, reason: str,
                      params: dict, suffix: str, new_assignment: SweepAssignment | None = None
                      ) -> tuple[JobManifest, SweepAssignment, RunResult]:
        retry = job.model_copy(update={"job_id": f"{job.job_id}-{suffix}", "params": params})
        target = (new_assignment or assignment).model_copy(update={"job_id": retry.job_id, "params": params})
        correction = CorrectionEvent(kind=kind, original_job_id=job.job_id, retry_job_id=retry.job_id,
                                     node_id=target.node_id or "", reason=reason,
                                     original_params=job.params, corrected_params=params)
        corrections.append(correction)
        await reporter.event({"type": "correction", **correction.model_dump()})
        if new_assignment:
            await reporter.event({"type": "assignment", **target.model_dump()})
        on_event(f"[{job.job_id}] correction: {kind}: {reason}; retrying as {retry.job_id} on {target.node_name}")
        return retry, target, await send_attempt(retry, target, monitor=True)

    async def dispatch(assignment: SweepAssignment) -> tuple[list[RunResult], RunResult]:
        if not assignment.node_id:
            on_event(f"[{assignment.job_id}] unscheduled: {assignment.reason}")
            result = RunResult(job_id=assignment.job_id, node_id="", status="rejected",
                               reason=f"scheduler found no eligible node: {assignment.reason}")
            await reporter.event({"type": "result", "job_id": assignment.job_id,
                                  "node_id": "", "run": result.model_dump()})
            return [result], result
        job = base_job.model_copy(update={
            "job_id": assignment.job_id,
            "params": {**base_job.params, **assignment.params},
        })
        on_event(f"[{job.job_id}] assigned to {assignment.node_name} (fit={assignment.fit_score:g})")
        await reporter.event({"type": "assignment", **assignment.model_dump()})
        final = await send_attempt(job, assignment, monitor=True)
        attempts = [final]

        note = final.verification_notes[-1] if final.verification_notes else None
        if final.status == "input-required" and note and note.verdict == "downsize" and note.suggested_params:
            job, assignment, final = await correct("downsize", job, assignment, note.reason,
                                                   {**job.params, **note.suggested_params}, "r1")
            attempts.append(final)

        if final.status == "failed" and is_node_lost(final.reason):
            fresh = [n for n in await _get_nodes(hub) if n["node_id"] != assignment.node_id]
            decision = choose_node(task, fresh)
            if decision.selected_node_id:
                moved = assignment.model_copy(update={
                    "node_id": decision.selected_node_id, "node_name": decision.selected_node_name,
                    "reason": f"re-assigned: {assignment.node_name} was lost mid-run"})
                job, assignment, final = await correct(
                    "reassign", job, assignment, f"{assignment.node_name} lost ({final.reason})",
                    job.params, "m1", new_assignment=moved)
                attempts.append(final)

        load_failure = f"aborted by coordinator: {LOAD_PREFIX}"
        if final.status == "failed" and final.reason.startswith(load_failure):
            fresh = [n for n in await _get_nodes(hub) if n["node_id"] != assignment.node_id]
            decision = choose_node(task, fresh)
            if decision.selected_node_id:
                moved = assignment.model_copy(update={
                    "node_id": decision.selected_node_id, "node_name": decision.selected_node_name,
                    "reason": f"rebalanced: {assignment.node_name} load changed mid-run"})
                job, assignment, final = await correct(
                    "rebalance", job, assignment, final.reason.removeprefix("aborted by coordinator: "),
                    job.params, "b1", new_assignment=moved)
                attempts.append(final)

        if final.status == "failed" and final.reason.startswith("aborted by coordinator") \
                and (slower := lower_lr(job.params)):
            job, assignment, final = await correct("diverged", job, assignment,
                                                   final.reason.removeprefix("aborted by coordinator: "),
                                                   slower, "d1")
            attempts.append(final)
        return attempts, final

    runs: list[RunResult] = []
    final_runs: list[RunResult] = []
    tried = [dict(c) for c in configs]
    round_assignments = assignments
    for round_no in range(1, max(1, max_rounds) + 1):
        dispatched = list(await asyncio.gather(*(dispatch(a) for a in round_assignments)))
        runs += [attempt for attempts, _ in dispatched for attempt in attempts]
        final_runs += [final for _, final in dispatched]
        if round_no == max_rounds:
            break
        ranked = rank(final_runs, objective)
        if not ranked:
            break
        best_run = ranked[0]
        proposals = propose_widening(tried, params_by_job[best_run.job_id], keys=search_keys)
        if not proposals:
            on_event(f"round {round_no}: best is inside the searched range; no widening needed")
            break
        fresh = await _get_nodes(hub)
        round_assignments = plan_sweep(sweep_id, [cfg for _, cfg in proposals], task, fresh,
                                       start=len(assignments) + 1)
        for (reason, cfg), new in zip(proposals, round_assignments):
            correction = CorrectionEvent(kind="widen", original_job_id=best_run.job_id, retry_job_id=new.job_id,
                                         node_id=new.node_id or "", reason=reason,
                                         original_params=params_by_job[best_run.job_id], corrected_params=cfg)
            corrections.append(correction)
            await reporter.event({"type": "correction", **correction.model_dump()})
            on_event(f"round {round_no + 1}: {reason}")
        assignments += round_assignments
        tried += [cfg for _, cfg in proposals]

    completed = sum(run.status == "completed" for run in final_runs)
    status = "completed" if completed == len(final_runs) else ("partial" if completed else "failed")

    # Cross-node verification of the top-k completed results on different hardware.
    verifications: list[VerificationResult] = []
    candidates = rank(final_runs, objective)[:max(0, verify_top_k)]
    if candidates:
        fresh_nodes = await _get_nodes(hub)
        for original in candidates:
            counter = iter(range(1, 10))

            async def rerun(orig: RunResult, node_id: str, node_name: str) -> RunResult:
                job = base_job.model_copy(update={"job_id": f"{orig.job_id}-v{next(counter)}",
                                                  "params": params_by_job.get(orig.job_id, base_job.params)})
                assignment = SweepAssignment(job_id=job.job_id, node_id=node_id, node_name=node_name,
                                             params=job.params, reason=f"cross-node verification of {orig.job_id}")
                await reporter.event({"type": "assignment", **assignment.model_dump()})
                on_event(f"[{orig.job_id}] verifying on {node_name} as {job.job_id}")
                rerun_result = await send_attempt(job, assignment)
                runs.append(rerun_result)
                return rerun_result

            verification = await verify_run(original, objective, task, fresh_nodes, rerun, rel_tol=rel_tol)
            verifications.append(verification)
            await reporter.event({"type": "verification", **verification.model_dump()})
            on_event(f"[{original.job_id}] cross-node {verification.verdict}: {verification.reason}")
    best = next((v.job_id for v in verifications if v.verdict == "reproduced"), None)

    outcome = SweepOutcome(sweep_id=sweep_id, status=status, assignments=assignments,
                           runs=runs, corrections=corrections, objective=objective,
                           verifications=verifications, best_job_id=best)
    await reporter.save({**outcome.model_dump(), "completed_at": time.time()})
    await reporter.event({"type": "sweep-complete", "status": status,
                          "completed": completed, "total": len(final_runs)})
    await reporter.close()
    return outcome
