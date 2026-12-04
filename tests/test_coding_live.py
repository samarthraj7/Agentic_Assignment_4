"""Coding mode while it runs: live agent activity, an unreachable laptop, and stopping a run."""
from __future__ import annotations

import asyncio
import json
import stat
import time

import httpx

from coordinator.chain import run_chain
from coordinator.llm import FakeLLM
from coordinator.web_coding import WebCodingPlanner
from hub.app import create_app
from hub.ledger import SqliteLedger
from node.coding.agents import run_agent, summarize_event
from shared.schemas import CodingResult, CodingTaskSpec
from tests.test_coding_web import PLAN


def test_agent_steps_become_readable_lines():
    edit = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Edit",
                                                           "input": {"file_path": "src/game.js"}}]}}
    assert summarize_event("claude-code", json.dumps(edit)) == "Editing src/game.js"
    run = {"type": "item.started", "item": {"type": "command_execution", "command": "npm test"}}
    assert summarize_event("codex", json.dumps(run)) == "Running npm test"
    assert summarize_event("codex", "not json") is None


def test_chatty_agent_does_not_freeze_and_streams_progress(tmp_path, monkeypatch):
    # The agent writes ~200 KB of JSON lines. Before streaming, the node only read output after the agent
    # exited, so a full 64 KB pipe blocked the agent until the task timed out.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "claude"
    line = json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Read", "input": {"file_path": "x" * 150}}]}})
    fake.write_text(f"#!/bin/sh\nfor i in $(seq 1 1200); do echo '{line}'; done\n"
                    "echo '{\"type\":\"result\",\"subtype\":\"success\",\"result\":\"done\"}'\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}:{__import__('os').environ['PATH']}")
    seen = []
    started = time.monotonic()
    run = run_agent("claude-code", tmp_path, "task", timeout_s=20, on_event=seen.append)
    assert time.monotonic() - started < 10 and not run.timed_out and run.exit_code == 0
    assert run.last_message == "done" and len(seen) > 100 and seen[-1].startswith("Claude Code finished")


def test_unreachable_laptop_is_a_failed_attempt_and_the_task_moves(tmp_path):
    nodes = [{"node_id": n, "name": n, "online": True, "telemetry": {"coding_agents": ["codex"]},
              "grant": {"coding": True, "allowed_repos": ["o/r"], "coding_agents": ["codex"]}} for n in ("a", "b", "c")]
    events = []

    async def dispatch(task, node_id):
        if node_id == "a":
            raise httpx.HTTPStatusError("503 node is offline", request=None, response=None)
        return CodingResult(task_id=task.task_id, plan_id=task.plan_id, node_id=node_id, agent=task.agent,
                            status="completed", branch=task.run_branch, commit_sha="c" * 40, test_passed=True)

    class Reporter:
        async def save(self, payload): pass
        async def event(self, payload): events.append(payload)
        async def close(self): pass

    async def get_nodes():
        return nodes

    spec = CodingTaskSpec(title="t", instructions="i", allowed_files=["a.py"], acceptance_command=["pytest"])
    out = asyncio.run(run_chain("plan1", "o/r", "main", [spec], "http://hub", dispatch=dispatch,
                                get_nodes=get_nodes, reporter=Reporter(), base_sha="b" * 40))
    assert out.tasks[0].status == "failed" and "laptop unreachable" in out.tasks[0].reason
    assert out.tasks[1].status == "completed" and out.status == "completed"
    assert [e["type"] for e in events].count("coding-reassign") == 1


def test_stop_cancels_the_run_and_clears_only_its_approvals(tmp_path):
    ledger = SqliteLedger(str(tmp_path / "mesh.db"))
    started = asyncio.Event()

    async def context(repo, branch):
        return {"tree": ["app.py"], "readme": "", "empty": False, "base_sha": "b" * 40}

    async def runner(thread_id, plan):  # a chain that keeps working until it is stopped
        started.set()
        await asyncio.sleep(3600)

    planner = WebCodingPlanner(ledger, db=str(tmp_path / "graph.db"), llm=FakeLLM([PLAN]), runner=runner,
                               context_reader=context)
    app = create_app(ledger, web_coding_planner=planner)

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hub") as c:
            plan = (await c.post("/plans", json={"goal": "build it", "project_type": "coding",
                                                 "github": {"repo": "owner/demo", "collaborators": ["owner"]}})).json()
            tid = plan["thread_id"]
            await c.post(f"/plans/{tid}/decision", json={"approved": True})
            await asyncio.wait_for(started.wait(), 5)
            for approval_id, job in (("mine", f"{tid}-00"), ("other", "someoneelse-00")):
                ledger.upsert_approval(approval_id, {"approval_id": approval_id, "job_id": job, "status": "pending",
                                                     "expires_at": time.time() + 600})
            stopped = (await c.post(f"/plans/{tid}/stop")).json()
            assert stopped["status"] == "cancelled" and stopped["approvals_cleared"] == ["mine"]
            assert ledger.get_approval("mine")["status"] == "denied"  # a waiting laptop reads this and gives up
            assert ledger.get_approval("other")["status"] == "pending"
            assert not planner.running and (await c.get(f"/plans/{tid}")).json()["status"] == "cancelled"
            assert (await c.post(f"/plans/{tid}/stop")).status_code == 409  # already stopped
            assert any(e["action"] == "plan.stop" for e in (await c.get("/audit")).json())
    asyncio.run(scenario())
