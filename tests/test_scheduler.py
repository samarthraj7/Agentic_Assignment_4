import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from coordinator.scheduler import choose_node, choose_nodes_for_sweep, score_node
from coordinator.memory import update_node_performance
from coordinator.sweep import plan_sweep
from node.telemetry import load_simulated_profile
from sim.mesh_sim import load_scenario
from shared.schemas import TaskProfile, Telemetry

ROOT = Path(__file__).parent.parent


def _node(node_id: str, profile_name: str, **overrides):
    profile = load_simulated_profile(str(ROOT / "sim" / "profiles" / profile_name))
    node = {
        "node_id": node_id,
        "name": node_id,
        "online": True,
        "capabilities": profile.capabilities.model_dump(),
        "telemetry": profile.telemetry.model_dump(),
    }
    return {**node, **overrides}


def test_gpu_task_goes_to_gpu_and_busy_owner_is_skipped():
    nodes = [
        _node("idle", "idle-cpu.json"),
        _node("busy", "busy-cpu.json"),
        _node("gpu", "gpu-box.json"),
    ]
    decision = choose_node(TaskProfile(needs_gpu=True, est_ram_gb=4, est_compute="large"), nodes)
    assert decision.selected_node_id == "gpu"
    busy = next(candidate for candidate in decision.candidates if candidate.node_id == "busy")
    assert not busy.eligible and "owner is active" in busy.reasons
    idle = next(candidate for candidate in decision.candidates if candidate.node_id == "idle")
    assert not idle.eligible and "CUDA" in idle.reasons[0]


def test_small_cpu_task_uses_idle_cpu_instead_of_gpu():
    decision = choose_node(TaskProfile(est_ram_gb=1, est_compute="small"), [
        _node("idle", "idle-cpu.json"),
        _node("gpu", "gpu-box.json"),
    ])
    assert decision.selected_node_id == "idle"
    assert decision.candidates[0].score > decision.candidates[1].score


def test_later_sweep_prefers_measured_faster_reliable_node():
    slow = _node("slow", "idle-cpu.json", performance={
        "ema_steps_per_s": 2, "timed_runs": 3, "executions": 3, "successes": 3, "reliability": 1,
    })
    fast = _node("fast", "idle-cpu.json", performance={
        "ema_steps_per_s": 8, "timed_runs": 3, "executions": 3, "successes": 3, "reliability": 1,
    })
    decision = choose_node(TaskProfile(), [slow, fast])
    assert decision.selected_node_id == "fast"
    assert decision.candidates[0].speed > decision.candidates[1].speed
    assert "3 timed run" in decision.candidates[0].reasons[1]


def test_run_history_learns_throughput_and_reliability():
    node = _node("n", "idle-cpu.json")
    completed = {"status": "completed", "duration_s": 2, "metrics": [{}, {}, {}, {}]}
    learned = update_node_performance(node, completed)
    assert learned["performance"] == {"executions": 1, "successes": 1, "reliability": 1.0,
                                      "ema_steps_per_s": 2.0, "timed_runs": 1,
                                      "timing": "node-reported"}
    learned = update_node_performance(learned, {"status": "failed", "duration_s": 1, "metrics": []})
    assert learned["performance"]["executions"] == 2
    assert learned["performance"]["reliability"] == 0.75


def test_sweep_assignments_account_for_virtual_queue_load():
    nodes = [
        _node("idle", "idle-cpu.json"),
        _node("busy", "busy-cpu.json"),
        _node("gpu", "gpu-box.json"),
    ]
    decisions = choose_nodes_for_sweep([TaskProfile()] * 4, nodes)
    selected = [decision.selected_node_id for decision in decisions]
    assert selected.count("idle") == 2
    assert selected.count("gpu") == 2
    assert "busy" not in selected

    assignments = plan_sweep("sweep123", [{"lr": value} for value in (0.1, 0.2, 0.3, 0.4)],
                             TaskProfile(), nodes)
    assert [assignment.job_id for assignment in assignments] == [
        "sweep123-01", "sweep123-02", "sweep123-03", "sweep123-04",
    ]
    assert all(assignment.node_id for assignment in assignments)
    assert all("speed=" in assignment.reason and "availability=" in assignment.reason
               for assignment in assignments)


def test_hard_rules_explain_why_no_node_is_eligible():
    task = TaskProfile(needs_gpu=True, est_ram_gb=64, min_cpu_count=32)
    result = score_node(task, _node("cpu", "idle-cpu.json", online=False))
    assert not result.eligible and result.score == 0
    assert any("offline" in reason for reason in result.reasons)
    assert any("CUDA" in reason for reason in result.reasons)
    assert any("RAM" in reason for reason in result.reasons)
    assert any("CPUs" in reason for reason in result.reasons)


def test_simulated_profiles_are_valid_and_label_fake_gpu():
    scenario = json.loads((ROOT / "sim" / "scenarios" / "three-nodes.json").read_text())
    assert len(scenario["nodes"]) == 3
    gpu = load_simulated_profile(str(ROOT / "sim" / "profiles" / "gpu-box.json"))
    assert gpu.capabilities.accelerator == "cuda"
    assert gpu.capabilities.gpus[0].name.startswith("Simulated")

    resilience = load_scenario(ROOT / "sim/scenarios/resilience.yaml")
    assert {node["name"] for node in resilience} == {
        "slow-node", "sleeping-node", "crash-node", "reconnecting-node",
    }
    assert {load_simulated_profile(node["profile"]).behavior for node in resilience} == {
        "slow", "sleeps-at-40%", "crash", "offline-then-back",
    }


@pytest.mark.parametrize("field,value", [("cpu_percent", 101), ("ram_free_gb", -1)])
def test_telemetry_rejects_impossible_values(field, value):
    data = {"cpu_percent": 10, "ram_free_gb": 4, field: value}
    with pytest.raises(ValidationError):
        Telemetry(**data)
