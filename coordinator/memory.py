"""Small, explainable long-term memories used by scheduling and planning."""
from __future__ import annotations

from statistics import median


def update_node_performance(node: dict, run: dict, alpha: float = 0.3, observed_s: float | None = None) -> dict:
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
    # Prefer the hub's own clock (submission to report) over the node's self-reported duration, so a node
    # cannot look fast by under-reporting its run time.
    duration = float(observed_s if observed_s else run.get("duration_s") or 0)
    performance["timing"] = "hub-observed" if observed_s else "node-reported"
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


def claimed_speed(capabilities: dict) -> float:
    """What a node's self-reported hardware implies about its speed (same formula the scheduler trusts)."""
    accelerator = 4.0 if capabilities.get("accelerator") == "cuda" else 1.0
    return float(capabilities.get("cpu_count") or 1) ** 0.5 * accelerator


def implausible_claims(nodes: list[dict], claim_ratio: float = 1.5, measured_ratio: float = 0.5) -> dict[str, str]:
    """Nodes whose self-reported hardware is contradicted by their measured throughput.

    Telemetry and capabilities are self-reported, so a node can claim "idle, 4×A100" to attract every job.
    Once at least two nodes have timed runs, a node that claims at least `claim_ratio`× the median hardware
    but measures at most `measured_ratio`× the median throughput is flagged and the scheduler skips it.
    ponytail: throughput is steps/s across whatever jobs each node ran, so it is only comparable when nodes
    run similar jobs (true within a sweep); per-job-type baselines if workloads become very mixed.
    """
    measured = {n["node_id"]: float((n.get("performance") or {}).get("ema_steps_per_s", 0)) for n in nodes}
    timed = [n for n in nodes if measured[n["node_id"]] > 0]
    if len(timed) < 2:
        return {}
    claim_mid = median(claimed_speed(n.get("capabilities") or {}) for n in timed)
    measured_mid = median(measured[n["node_id"]] for n in timed)
    flagged = {}
    for n in timed:
        claim = claimed_speed(n.get("capabilities") or {}) / claim_mid
        actual = measured[n["node_id"]] / measured_mid
        if claim >= claim_ratio and actual <= measured_ratio:
            flagged[n["node_id"]] = (f"hardware claim not matched by measured speed: claims {claim:.1f}x the median "
                                     f"machine but measured {actual:.2f}x the median throughput")
    return flagged
