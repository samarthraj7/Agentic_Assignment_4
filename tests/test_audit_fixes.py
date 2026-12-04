"""Fixes from the 2026-12-03 submission audit: replayed signed messages, node-reported timing, and
feedback that silently did nothing when no LLM is configured."""
import asyncio
import time
from pathlib import Path

import httpx

from coordinator.memory import update_node_performance
from coordinator.web_planner import WebPlanner
from hub.app import _find_job_id, create_app
from hub.ledger import SqliteLedger
from shared.signing import load_or_create_key, node_id_for, public_b64, sign

ROOT = Path(__file__).parent.parent


def test_signed_message_is_accepted_once(tmp_path):
    key = load_or_create_key(tmp_path / "k.pem")
    pub = public_b64(key)
    payload = {"node_id": node_id_for(pub), "public_key": pub, "name": "n", "capabilities": {}, "card": {},
               "ts": time.time()}
    body = {"payload": payload, "signature": sign(key, payload)}
    app = create_app(SqliteLedger(str(tmp_path / "m.db")))

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hub") as c:
            assert (await c.post("/register", json=body)).status_code == 200
            replay = await c.post("/register", json=body)  # same bytes, inside the 120 s window
            assert replay.status_code == 401 and "replayed" in replay.json()["detail"]
    asyncio.run(scenario())


def test_hub_clock_overrides_a_node_that_under_reports_its_run_time():
    run = {"status": "completed", "duration_s": 0.5, "metrics": [{"step": i} for i in range(10)]}
    claimed = update_node_performance({}, run)["performance"]
    measured = update_node_performance({}, run, observed_s=10.0)["performance"]
    assert claimed["ema_steps_per_s"] == 20 and claimed["timing"] == "node-reported"
    assert measured["ema_steps_per_s"] == 1 and measured["timing"] == "hub-observed"


def test_job_id_is_found_in_an_a2a_body():
    body = {"jsonrpc": "2.0", "method": "SendStreamingMessage", "params": {"message": {"parts": [
        {"data": {"data": {"job_id": "abc-01", "entrypoint": "train.py", "files": {}}}}]}}}
    assert _find_job_id(body) == "abc-01"
    assert _find_job_id({"params": {"text": "job_id abc"}}) is None


def test_feedback_without_an_llm_is_refused_instead_of_ignored(tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    ledger = SqliteLedger(str(tmp_path / "m.db"))
    planner = WebPlanner(ledger, job_root=ROOT / "jobs", db=str(tmp_path / "g.db"))
    app = create_app(ledger, web_planner=planner)

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hub") as c:
            assert (await c.get("/health")).json()["planner"] == "fallback"
            plan = (await c.post("/plans", json={"goal": "tune lr", "job_name": "smoke"})).json()
            r = await c.post(f"/plans/{plan['thread_id']}/decision", json={"approved": False, "feedback": "bigger lr"})
            assert r.status_code == 409 and "Gemini is not configured" in r.json()["detail"]
            assert (await c.get(f"/plans/{plan['thread_id']}")).json()["status"] == "awaiting-approval"
    asyncio.run(scenario())
