"""Coordinator skeleton: plan assignments, dispatch A2A jobs concurrently, collect results."""
from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable

import httpx
from pydantic import BaseModel, Field

from coordinator.scheduler import choose_nodes_for_sweep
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


class CorrectionEvent(BaseModel):
    original_job_id: str
    retry_job_id: str
    node_id: str
    reason: str
    original_params: dict[str, float | int | str | bool]
    corrected_params: dict[str, float | int | str | bool]


async def _get_nodes(hub: str) -> list[dict]:
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.get(f"{hub.rstrip('/')}/nodes")
        response.raise_for_status()
        return response.json()


def plan_sweep(sweep_id: str, configs: list[dict], task: TaskProfile,
               nodes: list[dict]) -> list[SweepAssignment]:
    decisions = choose_nodes_for_sweep([task] * len(configs), nodes)
    assignments: list[SweepAssignment] = []
    for index, (params, decision) in enumerate(zip(configs, decisions, strict=True), start=1):
        winner = next((c for c in decision.candidates if c.node_id == decision.selected_node_id), None)
        reason = ""
        if not winner:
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
                    hub: str, on_event: EventFn = print) -> SweepOutcome:
    if not configs:
        raise ValueError("a sweep requires at least one configuration")
    sweep_id = uuid.uuid4().hex[:8]
    nodes = await _get_nodes(hub)
    assignments = plan_sweep(sweep_id, configs, task, nodes)

    # Lazy import avoids coupling the pure planning module to the CLI at import time.
    from cli.mesh import submit

    corrections: list[CorrectionEvent] = []

    async def send_attempt(job: JobManifest, assignment: SweepAssignment) -> RunResult:
        try:
            result = await submit(
                job, assignment.node_id, hub,
                on_event=lambda event: on_event(f"[{job.job_id}@{assignment.node_name}] {event}"),
            )
            if result:
                return RunResult.model_validate(result)
            return RunResult(job_id=job.job_id, node_id=assignment.node_id or "", status="failed",
                             reason="node returned no RunResult")
        except Exception as exc:
            return RunResult(job_id=job.job_id, node_id=assignment.node_id or "", status="failed",
                             reason=f"dispatch failed: {type(exc).__name__}: {exc}")

    async def dispatch(assignment: SweepAssignment) -> tuple[list[RunResult], RunResult]:
        if not assignment.node_id:
            on_event(f"[{assignment.job_id}] unscheduled: {assignment.reason}")
            result = RunResult(job_id=assignment.job_id, node_id="", status="rejected",
                               reason=f"scheduler found no eligible node: {assignment.reason}")
            return [result], result
        job = base_job.model_copy(update={
            "job_id": assignment.job_id,
            "params": {**base_job.params, **assignment.params},
        })
        on_event(f"[{job.job_id}] assigned to {assignment.node_name} (fit={assignment.fit_score:g})")
        first = await send_attempt(job, assignment)
        attempts = [first]
        if first.status == "input-required" and first.verification_notes:
            note = first.verification_notes[-1]
            if note.verdict == "downsize" and note.suggested_params:
                corrected_params = {**job.params, **note.suggested_params}
                retry = job.model_copy(update={"job_id": f"{job.job_id}-r1", "params": corrected_params})
                correction = CorrectionEvent(
                    original_job_id=job.job_id, retry_job_id=retry.job_id, node_id=assignment.node_id,
                    reason=note.reason, original_params=job.params, corrected_params=corrected_params,
                )
                corrections.append(correction)
                on_event(f"[{job.job_id}] correction: {note.reason}; retrying as {retry.job_id} "
                         f"with {note.suggested_params}")
                final = await send_attempt(retry, assignment)
                attempts.append(final)
                return attempts, final
        return attempts, first

    dispatched = list(await asyncio.gather(*(dispatch(assignment) for assignment in assignments)))
    runs = [attempt for attempts, _ in dispatched for attempt in attempts]
    final_runs = [final for _, final in dispatched]
    completed = sum(run.status == "completed" for run in final_runs)
    status = "completed" if completed == len(final_runs) else ("partial" if completed else "failed")
    return SweepOutcome(sweep_id=sweep_id, status=status, assignments=assignments,
                        runs=runs, corrections=corrections)
