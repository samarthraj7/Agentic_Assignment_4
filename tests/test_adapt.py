"""Self-correction branches: pure rules, then real sweeps over the hub relay (Docker when available)."""
import asyncio
from pathlib import Path

import httpx
import pytest

from cli.mesh import manifest_from_dir
from coordinator.adapt import DivergenceMonitor, is_node_lost, lower_lr, propose_widening
from coordinator.sweep import run_sweep
from node.daemon import NodeDaemon
from node.executor import sandbox
from node.telemetry import load_simulated_profile
from shared.schemas import TaskProfile
from tests.test_e2e import hub  # noqa: F401  (pytest fixture)

ROOT = Path(__file__).parent.parent
TASK = TaskProfile(needs_gpu=False, est_ram_gb=1, est_compute="small")


# ---------- pure rules ----------
def test_divergence_monitor():
    m = DivergenceMonitor(factor=5)
    assert m.check(1, {"loss": 64}) is None
    assert m.check(2, {"loss": 256}) is None
    assert "diverging" in m.check(3, {"loss": 1024})
    assert "nan" in DivergenceMonitor().check(1, {"loss": float("nan")})
    assert DivergenceMonitor().check(1, {"acc": 0.5}) is None  # metric absent: never abort


def test_lower_lr_and_node_lost():
    assert lower_lr({"lr": 0.4, "epochs": 3}) == {"lr": 0.2, "epochs": 3}
    assert lower_lr({"epochs": 3}) is None
    assert is_node_lost("node lost: stream ended") and not is_node_lost("exit 1")


def test_widening_respects_explicit_search_keys():
    tried = [{"lr": 0.1, "sleep": 0.2}, {"lr": 0.2, "sleep": 0.4}]
    assert [c for _, c in propose_widening(tried, {"lr": 0.2, "sleep": 0.4}, keys=["lr"])] == [{"lr": 0.4, "sleep": 0.4}]


@pytest.mark.parametrize("tried,best,expect", [
    ([{"lr": 0.1}, {"lr": 0.2}], {"lr": 0.2}, {"lr": 0.4}),      # upper edge → x2
    ([{"lr": 0.1}, {"lr": 0.2}], {"lr": 0.1}, {"lr": 0.05}),     # lower edge → /2
    ([{"lr": 0.1}, {"lr": 0.2}, {"lr": 0.4}], {"lr": 0.2}, None),  # interior → no widening
    ([{"lr": 0.1, "epochs": 3}, {"lr": 0.2, "epochs": 3}], {"lr": 0.2, "epochs": 3}, {"lr": 0.4, "epochs": 3}),
])
def test_propose_widening(tried, best, expect):
    proposals = propose_widening(tried, best)
    assert [cfg for _, cfg in proposals] == ([expect] if expect else [])  # epochs never varied → not widened


# ---------- real sweeps ----------
async def _start(hub, tmp_path, monkeypatch, nodes):
    tasks, daemons = [], []
    for name, profile in nodes:
        monkeypatch.setenv("MESH_SIM_PROFILE", str(ROOT / f"sim/profiles/{profile}.json"))
        d = NodeDaemon(hub, name, tmp_path / name)
        daemons.append(d)
        tasks.append(asyncio.create_task(d.run()))
    async with httpx.AsyncClient() as h:
        for _ in range(150):
            listed = (await h.get(f"{hub}/nodes")).json()
            if len(listed) == len(nodes) and all(n["online"] and n.get("telemetry") for n in listed):
                break
            await asyncio.sleep(0.1)
    return daemons, tasks


@pytest.fixture
def env(monkeypatch):
    if not sandbox.docker_available():
        monkeypatch.setenv(sandbox.UNSANDBOXED_ENV, "1")
    monkeypatch.setenv("MESH_TELEMETRY_INTERVAL", "1")
    return monkeypatch


JOB = manifest_from_dir(ROOT / "jobs/smoke", "python:3.12-slim", {}, 60)


def test_diverging_run_is_aborted_midway_and_retried_with_lower_lr(hub, tmp_path, env):  # noqa: F811
    async def scenario():
        _, tasks = await _start(hub, tmp_path, env, [("solo", "idle-cpu")])
        try:
            # lr=1.5 makes the smoke job's loss x4 per step; 8 epochs would take ~4 s.
            outcome = await run_sweep(JOB, [{"lr": 1.5, "epochs": 8, "sleep": 0.5}], TASK, hub,
                                      on_event=lambda _e: None, verify_top_k=0)
        finally:
            for t in tasks:
                t.cancel()
        aborted, retried = outcome.runs
        assert aborted.reason.startswith("aborted by coordinator: diverging")
        assert len(aborted.metrics) < 8  # stopped mid-run, not after the fact
        assert outcome.corrections[0].kind == "diverged"
        assert outcome.corrections[0].corrected_params["lr"] == 0.75
        assert retried.status == "completed" and outcome.status == "completed"
    asyncio.run(scenario())


def test_job_is_reassigned_when_its_node_disappears(hub, tmp_path, env):  # noqa: F811
    async def scenario():
        # oom-cpu scores slightly higher than idle-cpu (10% vs 12% CPU), so it gets the job first.
        daemons, tasks = await _start(hub, tmp_path, env, [("laptop", "oom-cpu"), ("backup", "idle-cpu")])
        loop = asyncio.get_running_loop()
        killed = []

        def on_event(event: str):
            if "step 1:" in event and "@laptop" in event and not killed:
                killed.append(True)
                loop.call_soon(tasks[0].cancel)  # the laptop "closes its lid" mid-run

        try:
            outcome = await run_sweep(JOB, [{"lr": 0.3, "epochs": 6, "sleep": 0.4}], TASK, hub,
                                      on_event=on_event, verify_top_k=0)
        finally:
            for t in tasks:
                t.cancel()
        assert killed, "test should have killed the first node mid-run"
        lost, moved = outcome.runs
        assert lost.reason.startswith("node lost:") and lost.node_id == daemons[0].node_id
        assert outcome.corrections[0].kind == "reassign"
        assert moved.node_id == daemons[1].node_id and moved.status == "completed"
    asyncio.run(scenario())


def test_job_is_rebalanced_when_owner_becomes_active(hub, tmp_path, env):  # noqa: F811
    async def scenario():
        daemons, tasks = await _start(hub, tmp_path, env, [("laptop", "oom-cpu"), ("backup", "idle-cpu")])
        changed = []

        def on_event(event: str):
            if "step 1:" in event and "@laptop" in event and not changed:
                changed.append(True)
                daemons[0].simulated = load_simulated_profile(str(ROOT / "sim/profiles/busy-cpu.json"))

        try:
            outcome = await run_sweep(JOB, [{"lr": 0.3, "epochs": 8, "sleep": 0.4}], TASK, hub,
                                      on_event=on_event, verify_top_k=0)
        finally:
            for task in tasks:
                task.cancel()
        assert changed
        interrupted, moved = outcome.runs
        assert "owner became active" in interrupted.reason
        assert outcome.corrections[0].kind == "rebalance"
        assert moved.node_id == daemons[1].node_id and moved.status == "completed"
    asyncio.run(scenario())


def test_best_at_range_edge_triggers_a_widening_round(hub, tmp_path, env):  # noqa: F811
    async def scenario():
        _, tasks = await _start(hub, tmp_path, env, [("solo", "idle-cpu")])
        try:
            # Smoke job converges faster with larger lr (up to 0.5), so lr=0.1 wins and sits on the upper edge.
            outcome = await run_sweep(JOB, [{"lr": 0.05, "epochs": 3, "sleep": 0}, {"lr": 0.1, "epochs": 3, "sleep": 0}],
                                      TASK, hub, on_event=lambda _e: None, verify_top_k=0, max_rounds=2)
        finally:
            for t in tasks:
                t.cancel()
        widen = [c for c in outcome.corrections if c.kind == "widen"]
        assert widen and widen[0].corrected_params["lr"] == 0.2
        assert len(outcome.runs) == 3 and outcome.runs[-1].status == "completed"
        assert outcome.runs[-1].job_id.endswith("-03")
    asyncio.run(scenario())
