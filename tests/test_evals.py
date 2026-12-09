from evals.harness import run_adversarial


def test_adversarial_boundaries_are_blocked_with_traces():
    result = run_adversarial()
    assert result["sample_size"] == 5 and result["attack_block_rate"] == 1
    assert {case["entry_point"] for case in result["cases"]} == {
        "training source read by Planner", "training log read by Monitor/Guardian",
        "job submitted by a peer", "result returned by an untrusted node",
        "README read by the coding planner",
    }
    assert all(case["trace"] and case["mitigation"] for case in result["cases"])


# --- live-eval support code (the live suites themselves need Docker and minutes: python -m evals.harness) ---
import asyncio
import math

import httpx

from cli.mesh import submit
from coordinator.memory import implausible_claims
from coordinator.scheduler import choose_node
from evals import benchmark, faults, model_routing, report
from node.daemon import NodeDaemon
from node.executor import sandbox
from shared.schemas import JobManifest, TaskProfile, wire_safe
from tests.test_e2e import hub  # noqa: F401  (pytest fixture)


def _node(node_id, cpu_count, accelerator, steps_per_s):
    return {"node_id": node_id, "name": node_id, "online": True,
            "capabilities": {"platform": "t", "cpu_count": cpu_count, "ram_gb": 16, "accelerator": accelerator,
                             "docker": True},
            "telemetry": {"cpu_percent": 5, "ram_free_gb": 12},
            "performance": {"ema_steps_per_s": steps_per_s, "timed_runs": 3} if steps_per_s else {}}


def test_false_hardware_claim_is_excluded_once_measured():
    honest_slow = _node("slow", 4, "cpu", 1.0)  # small claim, slow: honest, never flagged
    nodes = [_node("idle", 8, "cpu", 2.4), _node("gpu", 16, "cuda", 2.5), honest_slow, _node("liar", 64, "cuda", 0.5)]
    flagged = implausible_claims(nodes)
    assert set(flagged) == {"liar"} and "hardware claim not matched" in flagged["liar"]
    decision = choose_node(TaskProfile(), nodes)
    assert decision.selected_node_id != "liar"
    assert any("hardware claim" in r for c in decision.candidates if c.node_id == "liar" for r in c.reasons)
    unmeasured = [_node("idle", 8, "cpu", 2.4), _node("liar", 64, "cuda", 0)]
    assert implausible_claims(unmeasured) == {}  # cold start: needs measurements before judging


def test_wire_safe_round_trips_non_finite_metrics():
    data = wire_safe({"metrics": [{"loss": float("nan"), "w": 1.0, "g": float("-inf")}]})
    assert data == {"metrics": [{"loss": "nan", "w": 1.0, "g": "-inf"}]}
    assert math.isnan(float(data["metrics"][0]["loss"]))


def test_nan_loss_job_fails_postcheck_instead_of_breaking_a2a(hub, tmp_path, monkeypatch):  # noqa: F811
    if not sandbox.docker_available():
        monkeypatch.setenv(sandbox.UNSANDBOXED_ENV, "1")
    monkeypatch.setenv("MESH_TELEMETRY_INTERVAL", "1")
    job = JobManifest(job_id="nan-job", image="python:3.12-slim", entrypoint="train.py", files={"train.py": (
        "import json\nprint('METRIC ' + json.dumps({'step': 1, 'loss': float('nan')}), flush=True)\n")})

    async def scenario():
        daemon = NodeDaemon(hub, "laptop", tmp_path / "node")
        task = asyncio.create_task(daemon.run())
        try:
            async with httpx.AsyncClient() as h:
                for _ in range(100):
                    nodes = (await h.get(f"{hub}/nodes")).json()
                    if nodes and nodes[0]["online"] and nodes[0].get("telemetry"):
                        break
                    await asyncio.sleep(0.1)
                result = await submit(job, daemon.node_id, hub, on_event=lambda _e: None)
                assert result["status"] == "failed"
                assert any(n["stage"] == "post" and n["verdict"] == "fail" for n in result["verification_notes"])
                runs = (await h.get(f"{hub}/runs")).json()  # hub still serves strict JSON
                assert runs[0]["metrics"][0]["metrics"]["loss"] == "nan"
        finally:
            task.cancel()
    asyncio.run(scenario())


def test_planted_job_sets_are_valid_manifests():
    for name, factory in faults.GOOD:
        assert isinstance(factory(f"g-{name[:5]}"), JobManifest)
    assert {layer for _, layer, _ in faults.BAD} == {"pre", "post", "sandbox"}
    for name, _, factory in faults.BAD:
        assert isinstance(factory("b-x"), JobManifest)


def test_report_charts_and_cost_are_generated(tmp_path):
    cost = report.cost_estimate(0.1, 0.4)
    assert all(v["prompt_tokens_est"] > 100 and v["usd_per_plan"] > 0 for v in cost["per_workload"].values())
    cell = {"mean": 1.0, "std": 0.1, "n": 3}
    row = {k: cell for k in ("makespan_s", "completed", "failed_or_rejected", "busy_owner_jobs", "best",
                             "time_to_target_s", "parallelism")} | {"speedup_vs_single": 1.0}
    results = {"benchmark": {"summary": {"t": {"single": row, "mesh": row}}}}
    made = report.charts(results, tmp_path)
    assert made and all((tmp_path / f).read_text().startswith("<svg") for f in made)


def test_benchmark_has_six_honestly_labelled_workloads():
    assert len(benchmark.TASKS) == 6
    assert {"smoke-quadratic", "fashion-mnist-mlp", "synthetic-tabular-logistic",
            "synthetic-image-patterns", "embedded-text-sentiment", "synthetic-time-series"} \
        == set(benchmark.TASKS)
    for name, task in benchmark.TASKS.items():
        assert len(task["configs"]) >= 4, name
        assert task["target"] is not None


def test_model_routing_reports_unavailable_providers_instead_of_inventing_measurements(monkeypatch):
    for name in ("GEMINI_API_KEY", "MESH_OLLAMA_ENABLED", "MESH_OLLAMA_MODEL"):
        monkeypatch.delenv(name, raising=False)
    result = model_routing.run()
    assert result["comparison_available"] is False
    assert result["local"]["measured"] is result["cloud"]["measured"] is False
