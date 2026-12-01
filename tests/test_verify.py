"""Cross-node verification: unit logic plus a real sweep with one dishonest (rogue) node."""
import asyncio
from pathlib import Path

import httpx
import pytest

from cli.mesh import manifest_from_dir
from coordinator.sweep import run_sweep
from coordinator.verify import Objective, agree, rank, verify_run
from node.daemon import NodeDaemon
from node.executor import sandbox
from shared.schemas import MetricEvent, RunResult, TaskProfile
from tests.test_e2e import hub  # noqa: F401  (pytest fixture)

ROOT = Path(__file__).parent.parent
TASK = TaskProfile(needs_gpu=False, est_ram_gb=1, est_compute="small")


def _node(node_id):
    return {"node_id": node_id, "name": node_id, "online": True,
            "capabilities": {"platform": "sim", "cpu_count": 4, "ram_gb": 8, "accelerator": "cpu", "docker": True},
            "telemetry": {"cpu_percent": 10, "ram_free_gb": 6}}


def _run(job_id, node_id, loss, status="completed"):
    return RunResult(job_id=job_id, node_id=node_id, status=status,
                     metrics=[MetricEvent(step=1, metrics={"loss": loss * 2}), MetricEvent(step=2, metrics={"loss": loss})])


def _rerun_with(values):
    """Fake re-run: node_id -> loss that node would report."""
    async def rerun(orig, node_id, node_name):
        return _run(f"{orig.job_id}-v", node_id, values[node_id])
    return rerun


NODES = [_node("a"), _node("b"), _node("c")]


def test_rank_and_agree():
    runs = [_run("x", "a", 0.5), _run("y", "a", 0.1), _run("z", "a", float("nan")), _run("w", "a", 0.0, "failed")]
    assert [r.job_id for r in rank(runs, Objective())] == ["y", "x"]
    assert [r.job_id for r in rank(runs, Objective.parse("loss:max"))] == ["x", "y"]
    assert agree(1.0, 1.04, 0.05, 0) and not agree(1.0, 1.2, 0.05, 0) and not agree(None, 1.0, 0.05, 0)


@pytest.mark.parametrize("claimed,values,verdict,n_verifiers", [
    (0.1, {"b": 0.1, "c": 0.1}, "reproduced", 1),     # honest result, first verifier agrees
    (0.0001, {"b": 0.1, "c": 0.1}, "mismatch", 2),    # lying worker: both independent nodes disagree
    (0.1, {"b": 0.1, "c": 0.0001}, "reproduced", 2),  # lying verifier (c wins the tie, goes first) outvoted
])
def test_verify_run_verdicts(claimed, values, verdict, n_verifiers):
    result = asyncio.run(verify_run(_run("j", "a", claimed), Objective(), TASK, NODES, _rerun_with(values)))
    assert result.verdict == verdict and len(result.verifier_node_ids) == n_verifiers
    assert "a" not in result.verifier_node_ids  # never verified on the node that produced it


def test_unverified_when_no_other_node():
    result = asyncio.run(verify_run(_run("j", "a", 0.1), Objective(), TASK, [_node("a")], _rerun_with({})))
    assert result.verdict == "unverified" and "no other eligible node" in result.reason


def test_rogue_node_result_rejected_in_real_sweep(hub, tmp_path, monkeypatch):  # noqa: F811
    if not sandbox.docker_available():
        monkeypatch.setenv(sandbox.UNSANDBOXED_ENV, "1")
    monkeypatch.setenv("MESH_TELEMETRY_INTERVAL", "1")

    async def scenario():
        daemons = []
        for name, profile in [("honest-a", "idle-cpu"), ("honest-b", "idle-cpu"), ("rogue", "rogue-cpu")]:
            monkeypatch.setenv("MESH_SIM_PROFILE", str(ROOT / f"sim/profiles/{profile}.json"))
            daemons.append(NodeDaemon(hub, name, tmp_path / name))
        tasks = [asyncio.create_task(d.run()) for d in daemons]
        try:
            async with httpx.AsyncClient() as h:
                for _ in range(150):
                    nodes = (await h.get(f"{hub}/nodes")).json()
                    if len(nodes) == 3 and all(n["online"] and n.get("telemetry") for n in nodes):
                        break
                    await asyncio.sleep(0.1)
            rogue_id = daemons[2].node_id
            job = manifest_from_dir(ROOT / "jobs/smoke", "python:3.12-slim", {}, 60)
            configs = [{"lr": 0.3, "epochs": 4, "sleep": 0}] * 3
            outcome = await run_sweep(job, configs, TASK, hub, on_event=lambda _e: None, verify_top_k=3)

            by_job = {v.job_id: v for v in outcome.verifications}
            originals = {r.job_id: r for r in outcome.runs if r.job_id in by_job}
            rogue_jobs = [j for j, r in originals.items() if r.node_id == rogue_id]
            assert rogue_jobs, "scheduler should have given the rogue node one job"
            assert all(by_job[j].verdict == "mismatch" for j in rogue_jobs)  # fake 1000x-better loss rejected
            assert outcome.best_job_id and originals[outcome.best_job_id].node_id != rogue_id
            assert all(v.verdict == "reproduced" for j, v in by_job.items() if j not in rogue_jobs)

            async with httpx.AsyncClient() as h:  # verdicts reach the dashboard event log
                events = (await h.get(f"{hub}/sweeps/{outcome.sweep_id}/events")).json()
            assert sum(e["type"] == "verification" for e in events) == 3
        finally:
            for t in tasks:
                t.cancel()

    asyncio.run(scenario())
