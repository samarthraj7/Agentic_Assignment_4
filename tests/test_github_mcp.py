"""GitHub link for coding projects (IDs required and checked, report committed after approval) and the
Claude Code MCP server (can propose and inspect, cannot approve)."""
import asyncio
import json
import threading
import time
from functools import partial
from pathlib import Path

import httpx
import pytest
import uvicorn

from cli import mcp_server
from coordinator.llm import FakeLLM
from coordinator.web_planner import WebPlanner
from hub import github
from hub.app import create_app
from hub.ledger import SqliteLedger
from tests.test_e2e import _port

ROOT = Path(__file__).parent.parent
GOOD = {"configs": [{"lr": 0.05}, {"lr": 0.1}], "objective": "loss:min", "search_keys": ["lr"], "rationale": "grid"}
LINK = {"repo": "samarthraj7/Agentic_Assignment_4", "collaborators": ["samarthraj7", "RheshaVinod"]}


async def _done_runner(job, plan):
    return {"sweep_id": "s1", "status": "completed", "runs": [], "assignments": [], "corrections": [],
            "verifications": []}


def _app(tmp_path, replies):
    ledger = SqliteLedger(str(tmp_path / "mesh.db"))
    planner = WebPlanner(ledger, job_root=ROOT / "jobs", db=str(tmp_path / "graph.db"), llm=FakeLLM(replies),
                         runner=_done_runner)
    return create_app(ledger, web_planner=planner), planner


def _fake_github(calls):
    """GitHub API stand-in: RheshaVinod and samarthraj7 are collaborators, anyone else is not."""
    def handle(request: httpx.Request):
        calls.append((request.method, request.url.path, request.headers.get("authorization")))
        path = request.url.path
        if path.endswith("/collaborators/samarthraj7") or path.endswith("/collaborators/RheshaVinod"):
            return httpx.Response(204)
        if "/collaborators/" in path:
            return httpx.Response(404)
        if request.method == "GET" and "/contents/" in path:
            return httpx.Response(404)
        if request.method == "PUT":
            body = json.loads(request.content)
            assert "ExperimentMesh report" in body["message"]
            return httpx.Response(201, json={"commit": {"sha": "abc123"},
                                             "content": {"html_url": f"https://github.com/x/{path}"}})
        return httpx.Response(200, json={"full_name": "samarthraj7/Agentic_Assignment_4"})
    return httpx.MockTransport(handle)


def test_link_parsing_rejects_bad_ids():
    assert github.parse_link({"github": {"repo": "https://github.com/a/b.git", "collaborators": "@x, y y"}}) == \
        {"repo": "a/b", "collaborators": ["x", "y"]}
    for bad in ({"repo": "nope", "collaborators": ["x"]}, {"repo": "a/b", "collaborators": []},
                {"repo": "a/b", "collaborators": ["bad name!"]}):
        with pytest.raises(ValueError):
            github.parse_link({"github": bad})
    assert github.looks_like_coding("fix the failing unit tests in our repo")
    assert not github.looks_like_coding("find a stable learning rate for Fashion-MNIST")


def test_coding_project_requires_github_ids_and_commits_after_approval(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.setattr(github.httpx, "AsyncClient", partial(httpx.AsyncClient, transport=_fake_github(calls)))
    app, planner = _app(tmp_path, [GOOD, GOOD])

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hub") as c:
            goal = "tune the learning rate used by the training script in our repo"
            r = await c.post("/plans", json={"goal": goal, "job_name": "smoke"})
            assert r.status_code == 422 and r.json()["detail"]["code"] == "github-required"

            bad = {**LINK, "collaborators": ["samarthraj7", "stranger"]}
            r = await c.post("/plans", json={"goal": goal, "job_name": "smoke", "github": bad})
            assert r.status_code == 422 and "stranger is not a collaborator" in r.json()["detail"]

            plan = (await c.post("/plans", json={"goal": goal, "job_name": "smoke", "github": LINK})).json()
            assert plan["project_type"] == "coding" and plan["github"]["verified"] is True
            tid = plan["thread_id"]
            assert (await c.post(f"/plans/{tid}/github-commit")).status_code == 409  # nothing approved yet

            await c.post(f"/plans/{tid}/decision", json={"approved": True})
            await asyncio.gather(*planner.tasks)
            done = (await c.post(f"/plans/{tid}/github-commit")).json()
            assert done["github"]["commit"]["commit_sha"] == "abc123"
            assert done["github"]["commit"]["path"] == f"experimentmesh/reports/{tid}.md"
            assert any(e["action"] == "report.commit" for e in (await c.get("/audit")).json())

            ml = await c.post("/plans", json={"goal": "refactor the learning rate schedule", "job_name": "smoke",
                                              "project_type": "ml"})
            assert ml.status_code == 200 and ml.json()["github"] is None  # explicit override is respected
    asyncio.run(scenario())
    assert all(auth == "Bearer test-token" for _, _, auth in calls)


def test_without_token_link_is_format_checked_only(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    link = asyncio.run(github.verify_link(LINK))
    assert link["verified"] is False and "format checked only" in link["problems"][0]


@pytest.fixture
def live_hub(tmp_path):
    app, _ = _app(tmp_path, [GOOD])
    port = _port()
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True


def test_mcp_tools_propose_and_inspect_but_cannot_approve(live_hub, monkeypatch):
    monkeypatch.setenv("HUB_URL", live_hub)
    names = {t.name for t in asyncio.run(mcp_server.server.list_tools())}
    assert {"list_computers", "create_plan", "get_plan", "experiment_status"} <= names
    assert not any("approve" in n or "decide" in n for n in names)

    assert mcp_server.list_workloads() == ["fashion_mnist", "smoke"]
    assert mcp_server.list_computers() == []
    created = mcp_server.create_plan("tune learning rate", "smoke", project_type="ml")
    assert created["status"] == "awaiting-approval" and created["approve_at"].endswith(created["thread_id"])
    assert mcp_server.get_plan(created["thread_id"])["status"] == "awaiting-approval"
    refused = mcp_server.create_plan("refactor the repo", "smoke")
    assert refused["error"]["code"] == "github-required"
