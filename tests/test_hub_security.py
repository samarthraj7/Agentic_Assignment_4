"""Hub hardening: coordinator auth, rate limits, token never forwarded to nodes, tamper-evident audit log."""
import asyncio
import json
import sqlite3
import time

import httpx
import pytest

from hub.app import HOP_HEADERS, create_app
from hub.ledger import SqliteLedger
from shared.signing import load_or_create_key, node_id_for, public_b64, sign

SWEEP = {"status": "running"}


def _client(app, ip="127.0.0.1"):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(ip, 5555)), base_url="http://hub")


def _run(coro):
    return asyncio.run(coro)


def test_without_token_only_loopback_may_write(tmp_path):
    app = create_app(SqliteLedger(str(tmp_path / "m.db")), hub_token=None)

    async def go():
        async with _client(app, "10.1.2.3") as remote, _client(app) as local:
            assert (await remote.post("/sweeps/s1", json=SWEEP)).status_code == 401
            assert (await remote.post("/nodes/abc/a2a", json={})).status_code == 401  # job submission
            assert (await local.post("/sweeps/s1", json=SWEEP)).status_code == 200
    _run(go())


def test_token_required_for_sweep_writes_and_job_submission(tmp_path):
    app = create_app(SqliteLedger(str(tmp_path / "m.db")), hub_token="s3cret")

    async def go():
        async with _client(app) as h:  # loopback is NOT enough once a token is configured
            assert (await h.post("/sweeps/s1", json=SWEEP)).status_code == 401
            bad = {"Authorization": "Bearer nope"}
            good = {"Authorization": "Bearer s3cret"}
            assert (await h.post("/sweeps/s1", json=SWEEP, headers=bad)).status_code == 401
            assert (await h.post("/sweeps/s1", json=SWEEP, headers=good)).status_code == 200
            fake = {"type": "result", "job_id": "x", "run": {"status": "completed"}}
            assert (await h.post("/sweeps/s1/events", json=fake)).status_code == 401  # no forged verdicts
            assert (await h.post("/nodes/abc/a2a", json={})).status_code == 401
            assert (await h.post("/nodes/abc/a2a", json={}, headers=good)).status_code == 503  # authed; node offline
            assert (await h.get("/nodes/abc/.well-known/agent-card.json")).status_code == 503  # card GET stays public
    _run(go())


def test_hub_token_is_never_forwarded_to_nodes():
    assert "authorization" in HOP_HEADERS


def test_rate_limit_throttles_owner_token_guessing(tmp_path):
    app = create_app(SqliteLedger(str(tmp_path / "m.db")), rate_limits={"approval-decide": 3})

    async def go():
        async with _client(app) as h:
            codes = [(await h.post("/approvals/a1/decision", json={"token": "guess"})).status_code for _ in range(5)]
        assert codes == [404, 404, 404, 429, 429]
    _run(go())


def _register(key, name="n1"):
    pub = public_b64(key)
    p = {"node_id": node_id_for(pub), "public_key": pub, "name": name, "capabilities": {}, "card": {},
         "ts": time.time()}
    return {"payload": p, "signature": sign(key, p)}


def test_audit_log_is_hash_chained_and_detects_tampering(tmp_path):
    db = tmp_path / "m.db"
    app = create_app(SqliteLedger(str(db)))
    key = load_or_create_key(tmp_path / "k.pem")

    async def go():
        async with _client(app) as h:
            assert (await h.post("/register", json=_register(key))).status_code == 200
            assert (await h.post("/sweeps/s1", json=SWEEP)).status_code == 200
            assert (await h.post("/approvals/a1/decision", json={"token": "x"})).status_code == 404
            entries = (await h.get("/audit")).json()
            assert [e["action"] for e in entries] == ["node.register", "sweep.create"]
            assert entries[1]["prev_hash"] == entries[0]["hash"]
            assert (await h.get("/audit/verify")).json()["ok"] is True

            # An attacker with database access rewrites history: the chain breaks at that entry.
            con = sqlite3.connect(db)
            row = json.loads(con.execute("SELECT data FROM audit WHERE seq = 1").fetchone()[0])
            row["details"]["name"] = "someone-else"
            con.execute("UPDATE audit SET data = ? WHERE seq = 1", (json.dumps(row),))
            con.commit()
            con.close()
            report = (await h.get("/audit/verify")).json()
            assert report == {"ok": False, "entries": 1, "broken_at": 1}
    _run(go())


def test_audit_deletion_is_detected(tmp_path):
    db = tmp_path / "m.db"
    app = create_app(SqliteLedger(str(db)))
    keys = [load_or_create_key(tmp_path / f"k{i}.pem") for i in range(3)]

    async def go():
        async with _client(app) as h:
            for i, k in enumerate(keys):
                await h.post("/register", json=_register(k, f"n{i}"))
            con = sqlite3.connect(db)
            con.execute("DELETE FROM audit WHERE seq = 2")
            con.commit()
            con.close()
            assert (await h.get("/audit/verify")).json()["broken_at"] == 3
    _run(go())


def test_real_job_runs_with_hub_token_end_to_end(tmp_path, monkeypatch):
    import socket
    import threading
    from pathlib import Path

    import uvicorn

    from cli.mesh import manifest_from_dir, submit
    from node.daemon import NodeDaemon
    from node.executor import sandbox

    if not sandbox.docker_available():
        monkeypatch.setenv(sandbox.UNSANDBOXED_ENV, "1")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(SqliteLedger(str(tmp_path / "m.db")), hub_token="t0k"),
                                           port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    hub = f"http://127.0.0.1:{port}"

    async def go():
        daemon = NodeDaemon(hub, "tok-node", tmp_path / "node")
        task = asyncio.create_task(daemon.run())
        try:
            async with httpx.AsyncClient() as h:
                for _ in range(100):
                    nodes = (await h.get(f"{hub}/nodes")).json()
                    if nodes and nodes[0]["online"]:
                        break
                    await asyncio.sleep(0.1)
            job = manifest_from_dir(Path(__file__).parent.parent / "jobs/smoke", "python:3.12-slim",
                                    {"epochs": 2, "sleep": 0}, 60)
            monkeypatch.delenv("MESH_HUB_TOKEN", raising=False)
            with pytest.raises(Exception):  # no credential → relay refuses the A2A call
                await submit(job, daemon.node_id, hub, on_event=lambda _e: None)
            monkeypatch.setenv("MESH_HUB_TOKEN", "t0k")
            result = await submit(job.model_copy(update={"job_id": "ok1"}), daemon.node_id, hub, on_event=lambda _e: None)
            assert result["status"] == "completed"
            async with httpx.AsyncClient() as h:
                actions = [e["action"] for e in (await h.get(f"{hub}/audit")).json()]
                assert "relay.submit" in actions and "run.report" in actions
                assert (await h.get(f"{hub}/audit/verify")).json()["ok"] is True
        finally:
            task.cancel()
            server.should_exit = True
    _run(go())
