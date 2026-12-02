"""Owner kill switch: local `mesh pause` and remote web pause both stop running jobs and refuse new ones."""
import asyncio
import json
from pathlib import Path

import httpx
import pytest

from cli.mesh import main as mesh_cli, manifest_from_dir, submit
from node.daemon import DEFAULT_GRANT, NodeDaemon
from node.executor import sandbox
from shared.schemas import TaskProfile
from tests.test_e2e import hub  # noqa: F401  (pytest fixture)

ROOT = Path(__file__).parent.parent
OWNER_TOKEN = "owner-secret-123"


@pytest.fixture
def node_home(tmp_path, monkeypatch):
    if not sandbox.docker_available():
        monkeypatch.setenv(sandbox.UNSANDBOXED_ENV, "1")
    monkeypatch.setenv("MESH_TELEMETRY_INTERVAL", "1")
    home = tmp_path / "node"
    home.mkdir()
    (home / "grant.json").write_text(json.dumps({**DEFAULT_GRANT, "owner": "me", "approval_token": OWNER_TOKEN}))
    monkeypatch.setenv("MESH_HOME", str(home))  # so `mesh pause` targets this node
    return home


async def _online(hub, daemon):
    async with httpx.AsyncClient() as h:
        for _ in range(100):
            nodes = (await h.get(f"{hub}/nodes")).json()
            if nodes and nodes[0]["online"] and nodes[0].get("telemetry"):
                return
            await asyncio.sleep(0.1)


async def _paused_in_telemetry(hub, expect: bool):
    async with httpx.AsyncClient() as h:
        for _ in range(50):
            if (await h.get(f"{hub}/nodes")).json()[0]["telemetry"].get("paused") is expect:
                return True
            await asyncio.sleep(0.1)
    return False


def _job(job_id, epochs=3, sleep=0.0):
    return manifest_from_dir(ROOT / "jobs/smoke", "python:3.12-slim", {"epochs": epochs, "sleep": sleep}, 60) \
        .model_copy(update={"job_id": job_id})


def test_local_pause_kills_running_job_and_refuses_new_ones(hub, node_home):  # noqa: F811
    async def scenario():
        daemon = NodeDaemon(hub, "laptop", node_home)
        task = asyncio.create_task(daemon.run())
        try:
            await _online(hub, daemon)

            def on_event(event):
                if "step 1:" in event:
                    mesh_cli(["pause"])  # owner hits the kill switch while the job is running

            running = await submit(_job("long", epochs=30, sleep=0.3), daemon.node_id, hub, on_event=on_event)
            assert running["status"] == "failed" and "kill switch" in running["reason"]
            assert len(running["metrics"]) < 30  # killed mid-run, not left to finish

            refused = await submit(_job("new"), daemon.node_id, hub, on_event=lambda _e: None)
            assert refused["status"] == "rejected" and "paused" in refused["reason"]

            assert await _paused_in_telemetry(hub, True)
            async with httpx.AsyncClient() as h:  # scheduler now routes around this node
                decision = (await h.post(f"{hub}/schedule", json=TaskProfile().model_dump())).json()
            assert decision["selected_node_id"] is None
            assert any("kill switch" in r for c in decision["candidates"] for r in c["reasons"])

            mesh_cli(["resume"])
            ok = await submit(_job("after"), daemon.node_id, hub, on_event=lambda _e: None)
            assert ok["status"] == "completed"
        finally:
            task.cancel()

    asyncio.run(scenario())


def test_remote_pause_requires_owner_token_and_is_audited(hub, node_home):  # noqa: F811
    async def scenario():
        daemon = NodeDaemon(hub, "laptop", node_home)
        task = asyncio.create_task(daemon.run())
        try:
            await _online(hub, daemon)
            url = f"{hub}/nodes/{daemon.node_id}/control"
            async with httpx.AsyncClient() as h:
                assert (await h.post(url, json={"action": "pause", "token": "wrong"})).status_code == 401
                assert not daemon.paused
                r = (await h.post(url, json={"action": "pause", "token": OWNER_TOKEN})).json()
                assert r["delivered"] is True
                for _ in range(30):
                    if daemon.paused:
                        break
                    await asyncio.sleep(0.1)
                assert daemon.paused
                refused = await submit(_job("x"), daemon.node_id, hub, on_event=lambda _e: None)
                assert refused["status"] == "rejected"

                await h.post(url, json={"action": "resume", "token": OWNER_TOKEN})
                for _ in range(30):
                    if not daemon.paused:
                        break
                    await asyncio.sleep(0.1)
                assert not daemon.paused

                changed = await h.post(url, json={"action": "update-limits", "token": OWNER_TOKEN,
                                                  "limits": {"max_cpus": 1, "max_mem_gb": 2}})
                assert changed.status_code == 200
                for _ in range(30):
                    if daemon.grant.max_cpus == 1:
                        break
                    await asyncio.sleep(0.1)
                assert daemon.grant.max_cpus == 1 and daemon.grant.max_mem_gb == 2
                assert json.loads((node_home / "grant.json").read_text())["max_cpus"] == 1

                actions = [e["action"] for e in (await h.get(f"{hub}/audit?node_id={daemon.node_id}")).json()]
                assert {"auth.denied", "node.pause", "node.resume", "node.update-limits"} <= set(actions)
                assert (await h.get(f"{hub}/audit/verify")).json()["ok"] is True
        finally:
            task.cancel()

    asyncio.run(scenario())


def test_forged_control_frame_from_a_compromised_hub_is_ignored(tmp_path, node_home):
    daemon = NodeDaemon("http://127.0.0.1:1", "laptop", node_home)
    assert daemon.handle_control({"type": "control", "action": "pause", "token": "hub-guess"}) is False
    assert not daemon.paused
    assert daemon.handle_control({"type": "control", "action": "pause", "token": OWNER_TOKEN}) is True
    assert daemon.paused
