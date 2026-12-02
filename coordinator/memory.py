"""Small, explainable long-term memories used by scheduling and planning."""
from __future__ import annotations

from statistics import median


def update_node_performance(node: dict, run: dict, alpha: float = 0.3) -> dict:
    """Return a node record with an EMA throughput and Bayesian reliability update.

    Policy/approval rejections do not describe machine reliability, so only completed, failed, and
    timed-out executions affect it. Throughput uses metric steps per wall-clock second and is updated
    only when both values are meaningful.
    """
    performance = dict(node.get("performance") or {})
    status = run.get("status")
    if status in ("completed", "failed", "timeout"):
        executions = int(performance.get("executions", 0)) + 1
        successes = int(performance.get("successes", 0)) + (status == "completed")
        performance.update({"executions": executions, "successes": successes,
                            "reliability": round((successes + 2) / (executions + 2), 4)})
    duration = float(run.get("duration_s") or 0)
    steps = len(run.get("metrics") or [])
    if status == "completed" and duration > 0 and steps:
        observed = steps / duration
        previous = performance.get("ema_steps_per_s")
        performance["ema_steps_per_s"] = round(
            observed if previous is None else alpha * observed + (1 - alpha) * float(previous), 4)
        performance["timed_runs"] = int(performance.get("timed_runs", 0)) + 1
    return {**node, "performance": performance}


def learned_speed_factors(nodes: list[dict]) -> dict[str, float]:
    """Normalize learned throughput across currently considered nodes and dampen outliers."""
    measured = {node["node_id"]: float((node.get("performance") or {}).get("ema_steps_per_s", 0))
                for node in nodes}
    positive = [value for value in measured.values() if value > 0]
    if len(positive) < 2:
        return {node["node_id"]: 1.0 for node in nodes}
    center = median(positive)
    return {node["node_id"]: max(0.5, min(2.0, (value / center) ** 0.5)) if value > 0 else 1.0
            for node, value in ((node, measured[node["node_id"]]) for node in nodes)}
