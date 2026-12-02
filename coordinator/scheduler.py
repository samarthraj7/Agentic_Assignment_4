"""Deterministic, explainable hardware- and load-aware node selection."""
from __future__ import annotations

from copy import deepcopy

from coordinator.memory import implausible_claims, learned_speed_factors
from shared.schemas import FitScore, NodeCapabilities, SchedulingDecision, TaskProfile, Telemetry


def _fallback_telemetry(caps: NodeCapabilities) -> Telemetry:
    return Telemetry(cpu_percent=0, ram_free_gb=caps.ram_gb,
                     vram_free_gb=max((gpu.vram_gb for gpu in caps.gpus), default=None))


def score_node(task: TaskProfile, node: dict, learned_speed_factor: float = 1.0,
               implausible: str | None = None) -> FitScore:
    caps = NodeCapabilities.model_validate(node["capabilities"])
    telemetry = Telemetry.model_validate(node.get("telemetry") or _fallback_telemetry(caps))
    reasons: list[str] = []

    if not node.get("online", False):
        reasons.append("node is offline")
    if not caps.docker:
        reasons.append("Docker sandbox unavailable")
    if task.needs_gpu and caps.accelerator != "cuda":
        reasons.append("task requires a CUDA GPU")
    if task.needs_gpu and telemetry.vram_free_gb is not None and telemetry.vram_free_gb <= 0:
        reasons.append("no free GPU memory")
    if caps.cpu_count < task.min_cpu_count:
        reasons.append(f"needs at least {task.min_cpu_count} CPUs")
    if telemetry.ram_free_gb < task.est_ram_gb:
        reasons.append(f"needs {task.est_ram_gb:g} GB RAM; {telemetry.ram_free_gb:g} GB free")
    if telemetry.owner_active:
        reasons.append("owner is active")
    if telemetry.paused:
        reasons.append("owner paused this node (kill switch)")
    if implausible:
        reasons.append(implausible)

    node_id, name = node["node_id"], node.get("name", node["node_id"])
    if reasons:
        return FitScore(node_id=node_id, name=name, eligible=False, reasons=reasons)

    # Reserve scarce GPUs for jobs that benefit from them. CPU-only tasks get a small GPU-node
    # penalty so an idle CPU node wins instead of occupying the accelerator host.
    accelerator_bonus = 4.0 if task.needs_gpu else (0.75 if caps.accelerator == "cuda" else 1.0)
    compute_weight = {"small": 0.5, "medium": 1.0, "large": 1.5}[task.est_compute]
    speed = round((caps.cpu_count ** 0.5) * accelerator_bonus * compute_weight * learned_speed_factor, 4)
    cpu_availability = max(0.05, 1.0 - telemetry.cpu_percent / 100)
    battery_penalty = 0.6 if telemetry.on_battery else 1.0
    queue_penalty = 1.0 / (1 + telemetry.running_jobs + telemetry.queue_depth)
    availability = round(cpu_availability * battery_penalty * queue_penalty, 4)
    performance = node.get("performance") or {}
    reliability = min(1.0, max(0.0, float(node.get("reliability", performance.get("reliability", 1.0)))))
    score = round(speed * availability * reliability, 4)
    return FitScore(node_id=node_id, name=name, eligible=True, score=score, speed=speed,
                    availability=availability, reliability=reliability,
                    reasons=["passed GPU, RAM, CPU, Docker, and owner-activity checks",
                             f"learned speed factor={learned_speed_factor:.3g} from "
                             f"{performance.get('timed_runs', 0)} timed run(s)"])


def choose_node(task: TaskProfile, nodes: list[dict]) -> SchedulingDecision:
    factors, flagged = learned_speed_factors(nodes), implausible_claims(nodes)
    candidates = [score_node(task, node, factors[node["node_id"]], flagged.get(node["node_id"])) for node in nodes]
    eligible = [candidate for candidate in candidates if candidate.eligible]
    winner = max(eligible, key=lambda candidate: (candidate.score, candidate.node_id), default=None)
    return SchedulingDecision(
        selected_node_id=winner.node_id if winner else None,
        selected_node_name=winner.name if winner else None,
        candidates=sorted(candidates, key=lambda candidate: candidate.score, reverse=True),
    )


def choose_nodes_for_sweep(tasks: list[TaskProfile], nodes: list[dict]) -> list[SchedulingDecision]:
    """Assign a sweep while accounting for jobs already assigned in this planning pass."""
    virtual_nodes = deepcopy(nodes)
    decisions: list[SchedulingDecision] = []
    for task in tasks:
        decision = choose_node(task, virtual_nodes)
        decisions.append(decision)
        if not decision.selected_node_id:
            continue
        selected = next(node for node in virtual_nodes if node["node_id"] == decision.selected_node_id)
        caps = NodeCapabilities.model_validate(selected["capabilities"])
        telemetry = Telemetry.model_validate(selected.get("telemetry") or _fallback_telemetry(caps))
        selected["telemetry"] = telemetry.model_copy(
            update={"running_jobs": telemetry.running_jobs + 1}
        ).model_dump()
    return decisions
