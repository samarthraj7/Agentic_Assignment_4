import asyncio
import hashlib
import time

import httpx

from hub.app import create_app
from hub.ledger import SqliteLedger
from shared.schemas import ApprovalRequest
from shared.signing import load_or_create_key, node_id_for, public_b64, sign


class FakePush:
    available = True
    public_key = "test-public-key"

    def __init__(self):
        self.sent = []

    def send(self, subscription, payload):
        self.sent.append((subscription, payload))


def test_pwa_assets_and_owner_bound_push_approval(tmp_path):
    ledger = SqliteLedger(str(tmp_path / "mesh.db"))
    push = FakePush()
    app = create_app(ledger, push_sender=push)
    key = load_or_create_key(tmp_path / "node.pem")
    pub, token = public_b64(key), "owner-only-token"
    node_id = node_id_for(pub)

    def signed(payload):
        payload = {**payload, "ts": time.time()}
        return {"node_id": node_id, "payload": payload, "signature": sign(key, payload)}

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hub") as client:
            registration = signed({"node_id": node_id, "public_key": pub, "name": "Rhesha-Laptop",
                                   "capabilities": {}, "card": {},
                                   "owner_token_sha256": hashlib.sha256(token.encode()).hexdigest()})
            assert (await client.post("/register", json=registration)).status_code == 200
            assert (await client.get("/manifest.webmanifest")).status_code == 200
            worker = await client.get("/service-worker.js")
            assert worker.status_code == 200 and "notificationclick" in worker.text

            subscription = {"endpoint": "https://push.example/device", "keys": {"p256dh": "p", "auth": "a"}}
            denied = await client.post("/push/subscriptions", json={"node_id": node_id, "token": "wrong",
                                                                     "subscription": subscription})
            assert denied.status_code == 401
            saved = await client.post("/push/subscriptions", json={"node_id": node_id, "token": token,
                                                                    "subscription": subscription})
            assert saved.status_code == 200
            assert len(ledger.list_push_subscriptions(node_id)) == 1

            approval = ApprovalRequest(approval_id="a1", job_id="job-1", node_id=node_id,
                                       node_name="Rhesha-Laptop", image="python:3.12-slim", cpus=1,
                                       mem_gb=1, timeout_s=60, code_sha256="0" * 64,
                                       token_sha256=hashlib.sha256(token.encode()).hexdigest(),
                                       expires_at=time.time() + 300)
            created = await client.post("/approvals", json=signed({"approval": approval.model_dump()}))
            assert created.status_code == 200
            assert push.sent[0][1]["approval_id"] == "a1"

    asyncio.run(scenario())


def test_push_subscription_survives_sqlite_reopen(tmp_path):
    path = str(tmp_path / "mesh.db")
    first = SqliteLedger(path)
    first.upsert_push_subscription("s1", "n1", {"subscription_id": "s1", "subscription": {"endpoint": "x"}})
    second = SqliteLedger(path)
    assert second.list_push_subscriptions("n1")[0]["subscription_id"] == "s1"
