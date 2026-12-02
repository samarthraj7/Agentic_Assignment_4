"""Mesh Chat API: prompt -> plan interrupt -> feedback/re-plan -> approve -> durable report."""
import asyncio
from pathlib import Path

import httpx

from coordinator.llm import FakeLLM
from coordinator.web_planner import WebPlanner
from hub.app import create_app
from hub.ledger import SqliteLedger

ROOT = Path(__file__).parent.parent
GOOD = {"configs": [{"lr": 0.05}, {"lr": 0.1}], "objective": "loss:min",
        "search_keys": ["lr"], "rationale": "small learning-rate grid"}


def test_mesh_chat_replans_runs_and_persists_report(tmp_path):
    ledger = SqliteLedger(str(tmp_path / "mesh.db"))
    revised = {**GOOD, "configs": [{"lr": 0.2}, {"lr": 0.4}],
               "rationale": "revised from human feedback"}

    async def runner(job, plan):
        await asyncio.sleep(0)
        return {"sweep_id": "web-sweep", "status": "completed", "runs": [], "assignments": [],
                "corrections": [], "verifications": []}

    planner = WebPlanner(ledger, job_root=ROOT / "jobs", db=str(tmp_path / "graph.db"),
                         llm=FakeLLM([GOOD, revised]), runner=runner)
    app = create_app(ledger, web_planner=planner)

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://hub") as client:
            assert (await client.get("/plan-jobs")).json() == ["fashion_mnist", "smoke"]
            created = (await client.post("/plans", json={"goal": "tune learning rate", "job_name": "smoke"})).json()
            assert created["status"] == "awaiting-approval"
            assert created["plan"]["configs"] == GOOD["configs"]

            replanned = (await client.post(f"/plans/{created['thread_id']}/decision", json={
                "approved": False, "feedback": "try a larger learning rate",
            })).json()
            assert replanned["status"] == "awaiting-approval"
            assert replanned["plan"]["configs"] == revised["configs"]

            started = (await client.post(f"/plans/{created['thread_id']}/decision",
                                         json={"approved": True})).json()
            assert started["status"] == "running"
            await asyncio.gather(*planner.tasks)
            finished = (await client.get(f"/plans/{created['thread_id']}")).json()
            assert finished["status"] == "completed"
            assert "Sweep web-sweep finished" in finished["report"]
            assert (await client.get("/plans")).json()[0]["thread_id"] == created["thread_id"]

        # The report is in the system of record, not only in WebPlanner memory.
        reopened = SqliteLedger(str(tmp_path / "mesh.db"))
        assert reopened.get_plan(created["thread_id"])["report"] == finished["report"]

    asyncio.run(scenario())


def test_mesh_chat_rejects_unknown_job_and_requires_boolean_decision(tmp_path):
    ledger = SqliteLedger(str(tmp_path / "mesh.db"))
    planner = WebPlanner(ledger, job_root=ROOT / "jobs", db=str(tmp_path / "graph.db"),
                         llm=FakeLLM([GOOD]), runner=lambda *_: None)
    app = create_app(ledger, web_planner=planner)

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hub") as client:
            bad = await client.post("/plans", json={"goal": "x", "job_name": "../../private"})
            assert bad.status_code == 422 and "unknown job" in bad.json()["detail"]
            assert (await client.post("/plans/nope/decision", json={"approved": "yes"})).status_code == 422

            # The browser chooses a server-owned workload, never an arbitrary container image.
            fashion = await client.post("/plans", json={
                "goal": "tune Fashion-MNIST", "job_name": "fashion_mnist", "image": "evil/miner",
            })
            assert fashion.status_code == 200
            assert fashion.json()["image"] == "experimentmesh/torch-cpu:0.1"

    asyncio.run(scenario())


def test_mesh_chat_loads_only_a_verified_prior(tmp_path):
    ledger = SqliteLedger(str(tmp_path / "mesh.db"))
    ledger.upsert_plan("old", {"thread_id": "old", "job_name": "smoke", "status": "completed",
                               "outcome": {"best_job_id": "best", "assignments": [
                                   {"job_id": "best", "params": {"lr": 0.075, "epochs": 4}},
                               ]}})
    planner = WebPlanner(ledger, job_root=ROOT / "jobs", db=str(tmp_path / "graph.db"),
                         llm=FakeLLM([GOOD]), runner=lambda *_: None)

    async def scenario():
        created = await planner.create("tune again", "smoke")
        assert created["warm_start"] == {"lr": 0.075, "epochs": 4}
        assert created["plan"]["configs"][0] == created["warm_start"]

    asyncio.run(scenario())


def test_mesh_chat_selects_the_job_specific_sandbox_image(tmp_path):
    ledger = SqliteLedger(str(tmp_path / "mesh.db"))
    planner = WebPlanner(ledger, job_root=ROOT / "jobs", db=str(tmp_path / "graph.db"),
                         llm=FakeLLM([GOOD]), runner=lambda *_: None)

    async def scenario():
        fashion = await planner.create("tune Fashion-MNIST", "fashion_mnist")
        assert fashion["image"] == "experimentmesh/torch-cpu:0.1"

    asyncio.run(scenario())
