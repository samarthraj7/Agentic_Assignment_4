"""Coding mode web flow: form -> validated plan -> approval -> durable live task chain."""
from __future__ import annotations

import asyncio

import httpx

from coordinator.llm import FakeLLM
from coordinator.web_coding import WebCodingPlanner
from hub.app import create_app
from hub.ledger import SqliteLedger
from hub.web import APP_HTML


PLAN = {
    "repo": "owner/demo", "base_branch": "main", "language": "python",
    "rationale": "two small, reviewable tasks",
    "tasks": [
        {"title": "Add feature", "instructions": "Implement the feature and its test.",
         "allowed_files": ["app.py", "test_app.py"],
         "acceptance_command": ["python", "-m", "pytest", "-q"]},
        {"title": "Document feature", "instructions": "Document the tested behavior.",
         "allowed_files": ["README.md"],
         "acceptance_command": ["python", "-m", "pytest", "-q"], "agent": "codex"},
    ],
}


def test_coding_mode_web_plan_approval_and_live_chain(tmp_path):
    ledger = SqliteLedger(str(tmp_path / "mesh.db"))
    calls = []

    async def context(repo, branch):
        assert (repo, branch) == ("owner/demo", "main")
        return {"tree": ["app.py", "test_app.py"], "readme": "demo", "empty": False,
                "base_sha": "b" * 40}

    async def runner(thread_id, plan):
        calls.append((thread_id, plan))
        return {"plan_id": thread_id, "repo": plan.repo, "branch": f"mesh/{thread_id}",
                "status": "completed", "tasks": [{
                    "title": "Add feature", "status": "completed", "node_name": "Rhesha-Laptop",
                    "agent": "claude-code", "commit_sha": "a" * 40,
                    "test_result": "2 passed", "guardian_verdict": "pass",
                }]}

    planner = WebCodingPlanner(ledger, db=str(tmp_path / "graph.db"), llm=FakeLLM([PLAN]),
                               runner=runner, context_reader=context)
    app = create_app(ledger, web_coding_planner=planner)

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hub") as client:
            created = (await client.post("/plans", json={
                "goal": "Add a tested feature", "project_type": "coding", "base_branch": "main",
                "github": {"repo": "owner/demo", "collaborators": ["owner"]},
            })).json()
            assert created["kind"] == "coding" and created["status"] == "awaiting-approval"
            assert created["repo_context"]["base_sha"] == "b" * 40
            assert created["plan"]["tasks"][1]["agent"] == "codex"
            assert calls == []

            started = (await client.post(f"/plans/{created['thread_id']}/decision",
                                         json={"approved": True})).json()
            assert started["status"] == "running"
            await asyncio.gather(*planner.tasks)
            finished = (await client.get(f"/plans/{created['thread_id']}")).json()
            assert finished["status"] == "completed"
            assert finished["outcome"]["tasks"][0]["node_name"] == "Rhesha-Laptop"
            assert finished["outcome"]["tasks"][0]["commit_sha"] == "a" * 40

        assert SqliteLedger(str(tmp_path / "mesh.db")).get_plan(created["thread_id"])["outcome"] == finished["outcome"]

    asyncio.run(scenario())


def test_coding_mode_form_chain_view_and_setup_step_five_are_served():
    for text in ("Coding project", "Base branch", "Live task chain", "Guardian",
                 "Step 5 · Connect a coding agent", "mesh agent check", "mesh agent connect"):
        assert text in APP_HTML
