"""Hub + node daemon + CLI submit, all in-process over real sockets."""
import asyncio
import json
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn

from cli.mesh import manifest_from_dir, submit
from coordinator.sweep import run_sweep
from hub.app import create_app
from hub.ledger import SqliteLedger
from node.daemon import DEFAULT_GRANT, NodeDaemon
from node.executor import sandbox
from shared.schemas import TaskProfile, VerificationNote
from shared.signing import load_or_create_key, node_id_for, public_b64, sign, verify

ROOT = Path(__file__).parent.parent


def _port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def hub(tmp_path):
    port = _port()
    server = uvicorn.Server(uvicorn.Config(create_app(SqliteLedger(str(tmp_path / "m.db"))),
                                           port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    t.join(5)


def test_register_rejects_tampered_and_mismatched(hub, tmp_path):
    key = load_or_create_key(tmp_path / "k.pem")
    pub = public_b64(key)
    p = {"node_id": node_id_for(pub), "public_key": pub, "name": "x", "capabilities": {}, "card": {}, "ts": time.time()}
    sig = sign(key, p)
    assert httpx.post(f"{hub}/register", json={"payload": {**p, "name": "evil"}, "signature": sig}).status_code == 401
    assert httpx.post(f"{hub}/register", json={"payload": {**p, "node_id": "deadbeef"}, "signature": sig}).status_code == 401
    stale = {**p, "ts": time.time() - 3600}
    assert httpx.post(f"{hub}/register", json={"payload": stale, "signature": sign(key, stale)}).status_code == 401
    assert httpx.post(f"{hub}/register", json={"payload": p, "signature": sig}).status_code == 200


def test_job_end_to_end_over_a2a_relay(hub, tmp_path, monkeypatch):
    if not sandbox.docker_available():
        monkeypatch.setenv(sandbox.UNSANDBOXED_ENV, "1")
    monkeypatch.setenv("MESH_SIM_PROFILE", str(ROOT / "sim" / "profiles" / "idle-cpu.json"))
    monkeypatch.setenv("MESH_TELEMETRY_INTERVAL", "1")

    async def scenario():
        daemon = NodeDaemon(hub, "tester", tmp_path / "node")
        task = asyncio.create_task(daemon.run())
        async with httpx.AsyncClient() as h:
            for _ in range(100):
                nodes = (await h.get(f"{hub}/nodes")).json()
                if nodes and nodes[0]["online"] and nodes[0].get("telemetry"):
                    break
                await asyncio.sleep(0.1)
            assert nodes[0]["node_id"] == daemon.node_id
            assert nodes[0]["telemetry"]["owner_active"] is False

            decision = (await h.post(f"{hub}/schedule", json={
                "needs_gpu": False, "est_ram_gb": 1, "est_compute": "small",
            })).json()
            assert decision["selected_node_id"] == daemon.node_id

            job = manifest_from_dir(ROOT / "jobs/smoke", "python:3.12-slim", {"epochs": 3, "sleep": 0}, 60)
            events = []
            result = await submit(job, daemon.node_id, hub, on_event=events.append)
            assert result["status"] == "completed" and len(result["metrics"]) == 3
            assert sum("step" in e for e in events) == 3  # metrics streamed through the relay
            notes = [VerificationNote.model_validate(raw) for raw in result["verification_notes"]]
            assert [note.stage for note in notes] == ["pre", "post"]
            assert notes[1].verdict == "pass"
            assert all(verify(daemon.pub, note.signing_payload(), note.signature) for note in notes)
            assert result["artifacts"][0]["path"] == "result.json"
            assert len(result["artifacts"][0]["sha256"]) == 64
            perf = next(n for n in (await h.get(f"{hub}/nodes")).json() if n["node_id"] == daemon.node_id)["performance"]
            assert perf["timing"] == "hub-observed"  # speed memory uses the hub's clock, not the node's claim

            sweep = await run_sweep(job, [
                {"lr": 0.1, "epochs": 2, "sleep": 0},
                {"lr": 0.2, "epochs": 2, "sleep": 0},
            ], TaskProfile(), hub, on_event=events.append)
            assert sweep.status == "completed"
            assert len(sweep.assignments) == 2 and len(sweep.runs) == 2
            assert {assignment.node_id for assignment in sweep.assignments} == {daemon.node_id}
            sweep_record = (await h.get(f"{hub}/sweeps/{sweep.sweep_id}")).json()
            assert sweep_record["status"] == "completed"
            sweep_events = (await h.get(f"{hub}/sweeps/{sweep.sweep_id}/events")).json()
            event_types = {event["type"] for event in sweep_events}
            assert {"sweep-start", "assignment", "metric", "result", "sweep-complete"} <= event_types

            bad = job.model_copy(update={"image": "evil/miner", "job_id": "bad1"})
            rejected = await submit(bad, daemon.node_id, hub, on_event=events.append)
            assert rejected["status"] == "rejected" and "allowlist" in rejected["reason"]
            grant_note = VerificationNote.model_validate(rejected["verification_notes"][0])
            assert grant_note.checks[0].name == "owner-grant" and not grant_note.checks[0].passed
            assert verify(daemon.pub, grant_note.signing_payload(), grant_note.signature)

            malicious = job.model_copy(update={
                "job_id": "bad-code", "files": {"train.py": "import socket\nprint(socket)"},
            })
            guarded = await submit(malicious, daemon.node_id, hub, on_event=events.append)
            assert guarded["status"] == "rejected" and "static code scan" in guarded["reason"]
            note = VerificationNote.model_validate(guarded["verification_notes"][0])
            assert note.verdict == "reject" and verify(daemon.pub, note.signing_payload(), note.signature)

            runs = (await h.get(f"{hub}/runs")).json()
            assert {r["status"] for r in runs} == {"completed", "rejected"}
        task.cancel()

    asyncio.run(scenario())


def test_guardian_downsize_is_retried_by_coordinator(hub, tmp_path, monkeypatch):
    if not sandbox.docker_available():
        monkeypatch.setenv(sandbox.UNSANDBOXED_ENV, "1")
    monkeypatch.setenv("MESH_SIM_PROFILE", str(ROOT / "sim" / "profiles" / "oom-cpu.json"))
    monkeypatch.setenv("MESH_TELEMETRY_INTERVAL", "1")

    async def scenario():
        daemon = NodeDaemon(hub, "oom-node", tmp_path / "oom-node")
        task = asyncio.create_task(daemon.run())
        async with httpx.AsyncClient() as client:
            for _ in range(100):
                nodes = (await client.get(f"{hub}/nodes")).json()
                if nodes and nodes[0]["online"] and nodes[0].get("telemetry"):
                    break
                await asyncio.sleep(0.1)

        base = manifest_from_dir(ROOT / "jobs/smoke", "python:3.12-slim", {}, 60)
        events = []
        outcome = await run_sweep(base, [{"batch_size": 512, "epochs": 1, "sleep": 0}],
                                  TaskProfile(), hub, on_event=events.append)
        assert outcome.status == "completed"
        assert [run.status for run in outcome.runs] == ["input-required", "completed"]
        assert outcome.corrections[0].original_params["batch_size"] == 512
        assert outcome.corrections[0].corrected_params["batch_size"] == 64
        assert any("correction:" in event for event in events)
        first_note = outcome.runs[0].verification_notes[0]
        assert verify(daemon.pub, first_note.signing_payload(), first_note.signature)
        task.cancel()

    asyncio.run(scenario())


def test_owner_approval_pauses_limits_and_can_deny(hub, tmp_path, monkeypatch):
    if not sandbox.docker_available():
        monkeypatch.setenv(sandbox.UNSANDBOXED_ENV, "1")
    monkeypatch.setenv("MESH_SIM_PROFILE", str(ROOT / "sim" / "profiles" / "idle-cpu.json"))
    monkeypatch.setenv("MESH_TELEMETRY_INTERVAL", "1")
    monkeypatch.setenv("MESH_APPROVAL_POLL_INTERVAL", "0.05")
    home = tmp_path / "approval-node"
    home.mkdir()
    token = "owner-test-secret"
    (home / "grant.json").write_text(json.dumps({
        **DEFAULT_GRANT, "owner": "approver", "require_approval": True, "approval_token": token,
    }))

    async def wait_for_approval(client, job_id):
        for _ in range(100):
            records = (await client.get(f"{hub}/approvals")).json()
            if matches := [record for record in records
                           if record["job_id"] == job_id and record["status"] == "pending"]:
                return matches[0]
            await asyncio.sleep(0.05)
        raise AssertionError(f"approval for {job_id} did not appear")

    async def scenario():
        daemon = NodeDaemon(hub, "approver", home)
        daemon_task = asyncio.create_task(daemon.run())
        async with httpx.AsyncClient() as client:
            page = await client.get(hub)
            assert page.status_code == 200 and "Live results" in page.text
            for _ in range(100):
                nodes = (await client.get(f"{hub}/nodes")).json()
                if nodes and nodes[0]["online"]:
                    break
                await asyncio.sleep(0.05)

            job = manifest_from_dir(ROOT / "jobs/smoke", "python:3.12-slim",
                                    {"epochs": 1, "sleep": 0}, 60)
            events = []
            submission = asyncio.create_task(submit(job, daemon.node_id, hub, on_event=events.append))
            pending = await wait_for_approval(client, job.job_id)
            assert not submission.done()
            assert "token_sha256" not in pending
            bad = await client.post(f"{hub}/approvals/{pending['approval_id']}/decision", json={
                "decision": "approved", "token": "wrong",
            })
            assert bad.status_code == 401
            too_high = await client.post(f"{hub}/approvals/{pending['approval_id']}/decision", json={
                "decision": "approved", "token": token, "limits": {"cpus": job.cpus + 1},
            })
            assert too_high.status_code == 422
            approved = await client.post(f"{hub}/approvals/{pending['approval_id']}/decision", json={
                "decision": "approved", "token": token,
                "limits": {"cpus": 0.5, "mem_gb": 0.5, "timeout_s": 30},
            })
            assert approved.status_code == 200
            assert approved.json()["status"] == "approved-with-limits"
            result = await submission
            assert result["status"] == "completed"
            assert result["approval_id"] == pending["approval_id"]
            assert any("input_required" in event for event in events)

            denied_job = job.model_copy(update={"job_id": "owner-denied"})
            denied_submission = asyncio.create_task(
                submit(denied_job, daemon.node_id, hub, on_event=events.append))
            denied_pending = await wait_for_approval(client, denied_job.job_id)
            denied = await client.post(f"{hub}/approvals/{denied_pending['approval_id']}/decision", json={
                "decision": "denied", "token": token, "reason": "Laptop needed for class",
            })
            assert denied.status_code == 200
            denied_result = await denied_submission
            assert denied_result["status"] == "rejected"
            assert denied_result["reason"] == "Laptop needed for class"
        daemon_task.cancel()

    asyncio.run(scenario())
