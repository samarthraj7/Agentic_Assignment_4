"""Cross-node verification: re-run the best results on *different* hardware and accept only what reproduces.

Nodes are owned by other people and are untrusted; a node can be buggy or lie about its metrics. A result
is accepted ("reproduced") only when an independent node gets the same objective within tolerance. If the
first re-run disagrees, a second independent node breaks the tie (2-of-3 agreement), so one bad verifier
can't sink an honest result and one lying worker can't promote a fake one.
"""
from __future__ import annotations

import math
from collections.abc import Awaitable, Callable
from typing import Literal

from pydantic import BaseModel

from coordinator.scheduler import choose_node
from shared.schemas import RunResult, TaskProfile

Verdict = Literal["reproduced", "mismatch", "unverified", "rerun-failed"]
RerunFn = Callable[[RunResult, str, str], Awaitable[RunResult]]  # (original, node_id, node_name) -> rerun


class Objective(BaseModel):
    metric: str = "loss"
    mode: Literal["min", "max"] = "min"

    @classmethod
    def parse(cls, spec: str) -> Objective:
        metric, _, mode = spec.partition(":")
        return cls(metric=metric, mode=mode or "min")


class VerificationResult(BaseModel):
    job_id: str
    original_node_id: str
    original_value: float | None
    verdict: Verdict
    verifier_node_ids: list[str] = []
    reproduced_values: list[float | None] = []
    rerun_job_ids: list[str] = []
    reason: str = ""


def final_value(run: RunResult, metric: str) -> float | None:
    for event in reversed(run.metrics):
        value = event.metrics.get(metric)
        if value is not None and math.isfinite(value):
            return value
    return None


def rank(runs: list[RunResult], objective: Objective) -> list[RunResult]:
    scored = [(final_value(r, objective.metric), r) for r in runs if r.status == "completed"]
    scored = [(v, r) for v, r in scored if v is not None]
    scored.sort(key=lambda item: item[0], reverse=objective.mode == "max")
    return [r for _, r in scored]


def agree(a: float | None, b: float | None, rel_tol: float, abs_tol: float) -> bool:
    return a is not None and b is not None and math.isclose(a, b, rel_tol=rel_tol, abs_tol=abs_tol)


async def verify_run(original: RunResult, objective: Objective, task: TaskProfile, nodes: list[dict],
                     rerun: RerunFn, rel_tol: float = 0.05, abs_tol: float = 1e-6) -> VerificationResult:
    claimed = final_value(original, objective.metric)
    result = VerificationResult(job_id=original.job_id, original_node_id=original.node_id,
                                original_value=claimed, verdict="unverified")
    used = {original.node_id}
    for attempt in (1, 2):
        decision = choose_node(task, [n for n in nodes if n["node_id"] not in used])
        if not decision.selected_node_id:
            if attempt == 1:
                result.reason = "no other eligible node to reproduce on"
            break
        used.add(decision.selected_node_id)
        rerun_run = await rerun(original, decision.selected_node_id, decision.selected_node_name or "")
        value = final_value(rerun_run, objective.metric) if rerun_run.status == "completed" else None
        result.verifier_node_ids.append(decision.selected_node_id)
        result.reproduced_values.append(value)
        result.rerun_job_ids.append(rerun_run.job_id)
        if value is None:
            result.verdict, result.reason = "rerun-failed", f"re-run on {decision.selected_node_name} {rerun_run.status}"
            continue
        if agree(claimed, value, rel_tol, abs_tol):
            result.verdict = "reproduced"
            result.reason = f"{objective.metric} {claimed:.6g} reproduced as {value:.6g} on {decision.selected_node_name}"
            return result
        result.verdict = "mismatch"
        result.reason = (f"{objective.metric} claimed {claimed:.6g} but {decision.selected_node_name} got {value:.6g}"
                         + ("; second verifier also disagrees" if attempt == 2 else ""))
        if attempt == 2 and len(result.reproduced_values) == 2 and agree(*result.reproduced_values, rel_tol, abs_tol):
            result.reason += " (both verifiers agree with each other: original result rejected)"
    return result
