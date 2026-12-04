from __future__ import annotations

import asyncio

import httpx

from coordinator.chain import eligible_nodes, run_chain
from hub.app import create_app
from hub.ledger import SqliteLedger
from shared.schemas import CodingResult, CodingTaskSpec


def _node(node_id: str, name: str, agents=("codex",)) -> dict:
    return {"node_id": node_id, "name": name, "online": True,
            "grant": {"coding": True, "allowed_repos": ["owner/demo"], "coding_agents": list(agents)},
            "telemetry": {"coding_agents": list(agents), "paused": False}}


class Reporter:
    def __init__(self):
        self.saved, self.events = [], []
    async def save(self, payload):
        self.saved.append(payload)
    async def event(self, payload):
        self.events.append(payload)
    async def close(self):
        pass


def test_chain_hands_off_sha_reassigns_and_checks_on_other_laptop():
    nodes = [_node("a", "Laptop A"), _node("b", "Laptop B")]
    calls = []
    commits = iter(["a" * 40, "b" * 40, "c" * 40])

    async def dispatch(task, node_id):
        calls.append((task, node_id))
        if task.task_index == 1 and node_id == "b" and not task.verification_only:
            return CodingResult(task_id=task.task_id, plan_id=task.plan_id, node_id=node_id,
                                agent=task.agent, status="failed", branch=task.run_branch,
                                expected_sha=task.expected_sha, reason="owner denied task")
        sha = task.expected_sha if task.verification_only else next(commits)
        return CodingResult(task_id=task.task_id, plan_id=task.plan_id, node_id=node_id,
                            agent=task.agent, status="completed", branch=task.run_branch,
                            expected_sha=task.expected_sha, commit_sha=sha or "", test_passed=True)

    specs = [
        CodingTaskSpec(title="setup", instructions="create project", allowed_files=["README.md"],
                       acceptance_command=["python", "-m", "pytest", "-q"]),
        CodingTaskSpec(title="feature", instructions="add feature", allowed_files=["app.py"],
                       acceptance_command=["python", "-m", "pytest", "-q"]),
        CodingTaskSpec(title="tests", instructions="add tests", allowed_files=["test_app.py"],
                       acceptance_command=["python", "-m", "pytest", "-q"]),
    ]
    reporter = Reporter()
    outcome = asyncio.run(run_chain("plan1", "owner/demo", "main", specs, "http://unused",
                                    dispatch=dispatch, get_nodes=lambda: asyncio.sleep(0, result=nodes),
                                    reporter=reporter))
    assert outcome.status == "completed"
    ordinary = [(task.task_index, node) for task, node in calls if not task.verification_only]
    assert ordinary == [(0, "a"), (1, "b"), (1, "a"), (2, "b")]
    assert calls[1][0].expected_sha == "a" * 40
    assert calls[2][0].expected_sha == "a" * 40
    assert calls[-1][0].verification_only and calls[-1][1] == "a"
    assert calls[-1][0].expected_sha == outcome.tasks[-1].commit_sha
    assert any(event["type"] == "coding-reassign" for event in reporter.events)


def test_chain_requires_different_laptop_for_final_check():
    nodes = [_node("a", "Only Laptop")]
    async def dispatch(task, node_id):
        return CodingResult(task_id=task.task_id, plan_id=task.plan_id, node_id=node_id,
                            agent=task.agent, status="completed", branch=task.run_branch,
                            commit_sha="a" * 40, test_passed=True)
    reporter = Reporter()
    result = asyncio.run(run_chain("p", "owner/demo", "main", [
        CodingTaskSpec(title="one", instructions="do it", acceptance_command=["pytest", "-q"])
    ], "http://unused", dispatch=dispatch, get_nodes=lambda: asyncio.sleep(0, result=nodes), reporter=reporter))
    assert result.status == "needs-human" and "different laptop" in result.reason
    assert eligible_nodes([{**nodes[0], "online": False}], "owner/demo") == []


def test_existing_repository_pins_task_zero_to_main_head_on_run_branch():
    nodes = [_node("a", "Laptop A"), _node("b", "Laptop B")]
    base_sha = "d" * 40
    seen = []

    async def dispatch(task, node_id):
        seen.append((task, node_id))
        sha = task.expected_sha if task.verification_only else "e" * 40
        return CodingResult(task_id=task.task_id, plan_id=task.plan_id, node_id=node_id,
                            agent=task.agent, status="completed", branch=task.run_branch,
                            expected_sha=task.expected_sha, commit_sha=sha, test_passed=True)

    result = asyncio.run(run_chain("existing", "owner/demo", "main", [
        CodingTaskSpec(title="feature", instructions="add it", allowed_files=["app.py"],
                       acceptance_command=["pytest", "-q"]),
    ], "http://unused", dispatch=dispatch, get_nodes=lambda: asyncio.sleep(0, result=nodes),
       reporter=Reporter(), base_sha=base_sha))
    first = seen[0][0]
    assert result.status == "completed"
    assert first.task_index == 0 and first.setup_task is False
    assert first.expected_sha == base_sha and first.run_branch == "mesh/existing"
    assert first.base_branch == "main"


def test_coding_run_endpoints_reuse_durable_ledger(tmp_path):
    ledger = SqliteLedger(str(tmp_path / "mesh.db"))
    app = create_app(ledger, hub_token="secret")
    async def scenario():
        headers = {"authorization": "Bearer secret"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hub") as client:
            created = await client.post("/coding-runs/p1", headers=headers, json={
                "plan_id": "p1", "repo": "owner/demo", "branch": "mesh/p1", "status": "running", "tasks": []
            })
            assert created.status_code == 200
            event = await client.post("/coding-runs/p1/events", headers=headers, json={
                "type": "coding-assignment", "task_id": "p1-00", "node_id": "node-a"
            })
            assert event.status_code == 200
            assert (await client.get("/coding-runs/p1")).json()["repo"] == "owner/demo"
            assert (await client.get("/coding-runs/p1/events")).json()[0]["type"] == "coding-assignment"
            assert (await client.get("/coding-runs")).json()[0]["plan_id"] == "p1"
    asyncio.run(scenario())
