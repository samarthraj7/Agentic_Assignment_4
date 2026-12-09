"""Hub: node registry, durable ledger, and an HTTP-over-WebSocket relay that carries raw A2A JSON-RPC
between clients and nodes behind NAT. The hub never rewrites A2A payloads; it is transport only.

Tunnel frames (JSON):
  hub->node  {"type":"challenge","nonce"} then {"type":"request","id","method","path","headers","body"(b64)}
  node->hub  {"type":"auth","signature"} then {"type":"start","id","status","headers"},
             {"type":"chunk","id","data"(b64)}, {"type":"end","id"}, {"type":"error","id","message"}
"""
from __future__ import annotations

import asyncio
import base64
import json
import hashlib
import secrets
import time
import uuid
from collections import defaultdict

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, Response, StreamingResponse

from coordinator.scheduler import choose_node
from coordinator.memory import update_node_performance
from coordinator.web_planner import WebPlanner
from coordinator.web_coding import WebCodingPlanner
from hub import github
from hub.ledger import make_ledger
from hub.push import PushSender
from hub.pwa import ICON, MANIFEST_JSON, PAIR_HTML, SERVICE_WORKER
from shared.device_approval import device_id_for, validate_decision_payload, verify_device_signature
from hub.security import AuditLog, CoordinatorAuth, RateLimiter, client_ip
from hub.web import APP_HTML
from shared.schemas import ApprovalLimits, ApprovalRequest, RunResult, TaskProfile, Telemetry, wire_safe
from shared.signing import node_id_for, verify

MAX_CLOCK_SKEW_S = 120
HOP_HEADERS = {"host", "content-length", "connection", "transfer-encoding", "keep-alive", "upgrade", "authorization"}
SWEEP_EVENT_TYPES = {"sweep-start", "assignment", "status", "metric", "correction", "result", "verification", "sweep-complete"}
CODING_EVENT_TYPES = {"coding-assignment", "coding-result", "coding-reassign", "coding-verification", "coding-complete",
                      "coding-progress", "coding-cancelled"}


class Tunnel:
    def __init__(self, ws: WebSocket):
        self.ws = ws
        self.pending: dict[str, asyncio.Queue] = {}
        self._send_lock = asyncio.Lock()

    async def send(self, frame: dict) -> None:
        async with self._send_lock:
            await self.ws.send_text(json.dumps(frame))


def _find_job_id(value, depth: int = 0) -> str | None:
    """The JobManifest's job_id inside an A2A JSON-RPC body, wherever the SDK nests the data part."""
    if depth > 8:
        return None
    if isinstance(value, dict):
        if isinstance(value.get("job_id"), str) and "entrypoint" in value:
            return value["job_id"]
        values = value.values()
    elif isinstance(value, list):
        values = value
    else:
        return None
    return next((found for v in values if (found := _find_job_id(v, depth + 1))), None)


def create_app(ledger=None, hub_token: str | None = None, rate_limits: dict[str, int] | None = None,
               web_planner: WebPlanner | None = None,
               web_coding_planner: WebCodingPlanner | None = None,
               push_sender: PushSender | None = None) -> FastAPI:
    app = FastAPI(title="ExperimentMesh Hub")
    app.state.ledger = ledger or make_ledger()
    auth = CoordinatorAuth(hub_token)
    limiter = RateLimiter(rate_limits)
    audit = app.state.audit = AuditLog(app.state.ledger)
    app.state.web_planner = web_planner or WebPlanner(app.state.ledger)
    app.state.web_coding_planner = web_coding_planner or WebCodingPlanner(app.state.ledger)
    app.state.push_sender = push_sender or PushSender.from_env()
    tunnels: dict[str, Tunnel] = {}
    sweep_subscribers: dict[str, set[asyncio.Queue]] = defaultdict(set)
    seen_signatures: dict[str, float] = {}
    submitted_at: dict[tuple[str, str], float] = {}  # ponytail: in-memory, one hub instance; lost on restart

    def _verified(body: dict, pub: str) -> dict:
        payload, sig = body.get("payload"), body.get("signature", "")
        if not isinstance(payload, dict) or not verify(pub, payload, sig):
            raise HTTPException(401, "bad signature")
        now = time.time()
        if abs(now - float(payload.get("ts", 0))) > MAX_CLOCK_SKEW_S:
            raise HTTPException(401, "stale or future timestamp (replay?)")
        # Inside the clock-skew window a captured message could be sent again; each signature is accepted once.
        # ponytail: in-memory, correct because Cloud Run runs one hub instance; move to the ledger if that changes.
        for old in [k for k, expiry in seen_signatures.items() if expiry < now]:
            del seen_signatures[old]
        if sig in seen_signatures:
            raise HTTPException(401, "replayed signed message")
        seen_signatures[sig] = now + 2 * MAX_CLOCK_SKEW_S
        return payload

    def _public_approval(record: dict) -> dict:
        return {key: value for key, value in record.items() if key != "token_sha256"}

    def _owner_authorized(node: dict, token: str) -> bool:
        expected = node.get("owner_token_sha256", "")
        supplied = hashlib.sha256(token.encode()).hexdigest()
        return bool(expected) and secrets.compare_digest(supplied, expected)

    async def _push_approval(approval: ApprovalRequest) -> None:
        sender = app.state.push_sender
        if not sender.available:
            return
        payload = {"title": f"Approval needed on {approval.node_name}",
                   "body": f"{approval.title or approval.job_id} is waiting for your decision.",
                   "url": "/#approvals", "approval_id": approval.approval_id}
        for record in app.state.ledger.list_push_subscriptions(approval.node_id):
            try:
                await asyncio.to_thread(sender.send, record["subscription"], payload)
            except Exception:  # expired or malformed browser endpoint; remove it instead of blocking the node
                app.state.ledger.delete_push_subscription(record["subscription_id"])

    @app.get("/", response_class=HTMLResponse)
    async def web_app():
        return APP_HTML

    @app.get("/manifest.webmanifest")
    async def manifest():
        return Response(MANIFEST_JSON, media_type="application/manifest+json")

    @app.get("/service-worker.js")
    async def service_worker():
        return Response(SERVICE_WORKER, media_type="application/javascript",
                        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"})

    @app.get("/pwa-icon.svg")
    async def pwa_icon():
        return Response(ICON, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/pair", response_class=HTMLResponse)
    async def pair_page():
        return PAIR_HTML

    @app.post("/pairings")
    async def create_pairing(body: dict, request: Request):
        limiter.hit(request, "register")
        node = app.state.ledger.get_node(str(body.get("node_id", "")))
        if not node:
            raise HTTPException(404, "unknown node")
        payload = _verified(body, node["public_key"])
        code_hash, expires_at = str(payload.get("code_sha256", "")), float(payload.get("expires_at", 0))
        if payload.get("node_id") != node["node_id"] or len(code_hash) != 64:
            raise HTTPException(422, "invalid pairing request")
        if expires_at <= time.time() or expires_at > time.time() + 600:
            raise HTTPException(422, "pairing must expire within ten minutes")
        record = {"code_sha256": code_hash, "node_id": node["node_id"], "node_name": node["name"],
                  "status": "pending", "expires_at": expires_at, "created_at": time.time()}
        app.state.ledger.upsert_pairing(code_hash, record)
        audit.append("device.pairing-created", f"node:{node['node_id']}", node["node_id"])
        return {"ok": True, "expires_at": expires_at}

    @app.post("/pairings/complete")
    async def complete_pairing(body: dict, request: Request):
        limiter.hit(request, "approval-decide")
        code, node_id, public_jwk = str(body.get("code", "")), str(body.get("node_id", "")), body.get("public_jwk")
        code_hash = hashlib.sha256(code.encode()).hexdigest()
        pairing = app.state.ledger.get_pairing(code_hash)
        if not pairing or pairing.get("node_id") != node_id:
            raise HTTPException(404, "pairing code not found")
        if pairing.get("status") != "pending" or time.time() >= float(pairing.get("expires_at", 0)):
            raise HTTPException(410, "pairing code expired or already used")
        if not isinstance(public_jwk, dict) or public_jwk.get("kty") != "EC" or public_jwk.get("crv") != "P-256":
            raise HTTPException(422, "phone must provide a P-256 public key")
        try:
            device_id = device_id_for(public_jwk)
        except (TypeError, ValueError):
            raise HTTPException(422, "invalid phone public key") from None
        device = {"device_id": device_id, "node_id": node_id, "public_jwk": public_jwk,
                  "paired_at": time.time(), "label": "Owner phone"}
        app.state.ledger.upsert_paired_device(node_id, device)
        app.state.ledger.upsert_pairing(code_hash, {**pairing, "status": "completed", "device": device})
        audit.append("device.paired", f"phone@{client_ip(request)}", node_id, device_id=device_id)
        return {"ok": True, "device_id": device_id}

    @app.get("/pairings/status")
    async def pairing_status(node_id: str, code: str):
        pairing = app.state.ledger.get_pairing(hashlib.sha256(code.encode()).hexdigest())
        if not pairing or pairing.get("node_id") != node_id:
            raise HTTPException(404, "pairing code not found")
        if time.time() >= float(pairing.get("expires_at", 0)) and pairing.get("status") == "pending":
            raise HTTPException(410, "pairing code expired")
        return {"status": pairing.get("status"), "device": pairing.get("device")}

    @app.get("/push/config")
    async def push_config():
        sender = app.state.push_sender
        return {"available": sender.available, "public_key": sender.public_key if sender.available else ""}

    @app.post("/push/subscriptions")
    async def save_push_subscription(body: dict, request: Request):
        limiter.hit(request, "approval-decide", str(body.get("node_id", "")))
        node_id, token = str(body.get("node_id", "")), str(body.get("token", ""))
        node = app.state.ledger.get_node(node_id)
        if not node:
            raise HTTPException(404, "unknown node")
        if not _owner_authorized(node, token):
            raise HTTPException(401, "invalid owner approval token")
        subscription = body.get("subscription")
        if not isinstance(subscription, dict) or not isinstance(subscription.get("endpoint"), str):
            raise HTTPException(422, "invalid push subscription")
        keys = subscription.get("keys") or {}
        if not all(isinstance(keys.get(key), str) and keys[key] for key in ("p256dh", "auth")):
            raise HTTPException(422, "push subscription is missing browser keys")
        subscription_id = hashlib.sha256(subscription["endpoint"].encode()).hexdigest()
        record = {"subscription_id": subscription_id, "node_id": node_id,
                  "subscription": subscription, "created_at": time.time()}
        app.state.ledger.upsert_push_subscription(subscription_id, node_id, record)
        audit.append("push.subscribe", f"owner@{client_ip(request)}", node_id,
                     subscription_id=subscription_id[:12])
        return {"ok": True, "subscription_id": subscription_id}

    @app.get("/health")
    async def health():
        return {"status": "ok", "server_time": time.time(), "ledger": type(app.state.ledger).__name__,
                "planner": app.state.web_planner.planner_mode()}

    @app.get("/plan-jobs")
    async def plan_jobs():
        return app.state.web_planner.jobs()

    @app.get("/plans")
    async def plans(limit: int = 25):
        return app.state.ledger.list_plans(min(max(limit, 1), 100))

    @app.get("/plans/{thread_id}")
    async def plan(thread_id: str):
        record = app.state.ledger.get_plan(thread_id)
        if not record:
            raise HTTPException(404, "unknown planning thread")
        return record

    @app.post("/plans")
    async def create_plan(body: dict, request: Request):
        auth.check(request)
        limiter.hit(request, "plan-create")
        if server := request.scope.get("server"):
            app.state.web_planner.use_local_hub(server[1])
            app.state.web_coding_planner.use_local_hub(server[1])
        goal, project_type = str(body.get("goal", "")), str(body.get("project_type", "auto"))
        try:
            link = github.parse_link(body)
            coding_mode = project_type == "coding"
            coding_link_required = coding_mode or (project_type == "auto" and github.looks_like_coding(goal))
            if coding_link_required and not link:
                raise HTTPException(422, {"code": "github-required", "message":
                                          "This is a coding project: add the GitHub repository and the GitHub "
                                          "username of every collaborator."})
            if link:
                link = await github.verify_link(link)
            if coding_mode:
                record = await app.state.web_coding_planner.create(
                    goal, link, str(body.get("base_branch", "main")))
            else:
                record = await app.state.web_planner.create(
                    goal, str(body.get("job_name", "smoke")), timeout_s=int(body.get("timeout_s", 600)),
                    github=link)
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from exc
        audit.append("plan.create", f"initiator@{client_ip(request)}", thread_id=record["thread_id"],
                     job_name=record.get("job_name", "coding"), source=(record.get("plan") or {}).get("source"))
        return record

    @app.post("/plans/{thread_id}/decision")
    async def decide_plan(thread_id: str, body: dict, request: Request):
        auth.check(request)
        limiter.hit(request, "plan-decision", thread_id)
        if not isinstance(body.get("approved"), bool):
            raise HTTPException(422, "approved must be true or false")
        configs = body.get("configs")
        if configs is not None and (not isinstance(configs, list) or not all(isinstance(c, dict) for c in configs)):
            raise HTTPException(422, "configs must be a list of objects")
        try:
            existing = app.state.ledger.get_plan(thread_id)
            if existing and existing.get("kind") == "coding":
                record = await app.state.web_coding_planner.decide(
                    thread_id, body["approved"], str(body.get("feedback", "")), body.get("tasks"))
            else:
                record = await app.state.web_planner.decide(
                    thread_id, body["approved"], str(body.get("feedback", "")), configs)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except (RuntimeError, ValueError, TypeError) as exc:
            raise HTTPException(409, str(exc)) from exc
        audit.append("plan.decide", f"initiator@{client_ip(request)}", thread_id=thread_id,
                     approved=body["approved"], feedback=bool(body.get("feedback")))
        return record

    @app.post("/plans/{thread_id}/stop")
    async def stop_plan(thread_id: str, request: Request):
        """Terminate a run from the website. Its laptops are told to stop, and its pending approvals go away."""
        auth.check(request)
        limiter.hit(request, "plan-decision", thread_id)
        record = app.state.ledger.get_plan(thread_id)
        if not record:
            raise HTTPException(404, "unknown planning thread")
        planner = app.state.web_coding_planner if record.get("kind") == "coding" else app.state.web_planner
        try:
            record = await planner.stop(thread_id)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        cleared = []
        for approval in app.state.ledger.list_approvals(500):
            if approval.get("status") == "pending" and str(approval.get("job_id", "")).startswith(f"{thread_id}-"):
                approval.update({"status": "denied", "reason": "experiment stopped", "cancelled": True,
                                 "decided_at": time.time()})
                app.state.ledger.upsert_approval(approval["approval_id"], approval)
                cleared.append(approval["approval_id"])
        if record.get("kind") == "coding" and (run := app.state.ledger.get_sweep(_coding_key(thread_id))):
            if run.get("status") == "running":
                app.state.ledger.upsert_sweep(_coding_key(thread_id), {**run, "status": "cancelled",
                                                                        "updated_at": time.time()})
        audit.append("plan.stop", f"initiator@{client_ip(request)}", thread_id=thread_id,
                     approvals_cleared=len(cleared))
        return {**record, "approvals_cleared": cleared}

    @app.post("/plans/{thread_id}/github-commit")
    async def commit_plan_report(thread_id: str, request: Request):
        """The initiator approves the final result; only then is the report committed to the project repo."""
        auth.check(request)
        limiter.hit(request, "plan-decision", thread_id)
        record = app.state.web_planner.get(thread_id)
        if not record:
            raise HTTPException(404, "unknown planning thread")
        if not record.get("github"):
            raise HTTPException(409, "this experiment is not linked to a GitHub repository")
        if record.get("status") != "completed" or not record.get("report"):
            raise HTTPException(409, "the experiment has no finished report to commit yet")
        try:
            commit = await github.commit_report(record)
        except RuntimeError as exc:
            raise HTTPException(502, str(exc)) from exc
        record = {**record, "github": {**record["github"], "commit": commit}, "updated_at": time.time()}
        app.state.ledger.upsert_plan(thread_id, record)
        audit.append("report.commit", f"initiator@{client_ip(request)}", thread_id=thread_id,
                     repo=record["github"]["repo"], commit_sha=commit["commit_sha"])
        return record

    @app.post("/register")
    async def register(body: dict, request: Request):
        limiter.hit(request, "register")
        payload = body.get("payload") or {}
        pub, node_id = payload.get("public_key", ""), payload.get("node_id", "")
        try:
            if node_id_for(pub) != node_id:
                raise HTTPException(401, "node_id does not match public key")
        except (ValueError, TypeError):
            raise HTTPException(401, "malformed public key")
        payload = _verified(body, pub)
        existing = app.state.ledger.get_node(node_id) or {}
        app.state.ledger.upsert_node(node_id, {**existing,
            "node_id": node_id, "name": payload["name"], "public_key": pub,
            "capabilities": payload["capabilities"], "card": payload["card"], "registered_at": payload["ts"],
            "owner_token_sha256": payload.get("owner_token_sha256", ""), "grant": payload.get("grant", {})})
        audit.append("node.register", f"node:{node_id}", node_id, name=payload["name"], ip=client_ip(request))
        return {"node_id": node_id}

    @app.get("/nodes")
    async def nodes():
        return [{**{k: v for k, v in n.items() if k not in ("card", "owner_token_sha256")},
                 "online": n["node_id"] in tunnels}
                for n in app.state.ledger.list_nodes()]

    @app.post("/nodes/{node_id}/telemetry")
    async def node_telemetry(node_id: str, body: dict, request: Request):
        limiter.hit(request, "telemetry", node_id)
        node = app.state.ledger.get_node(node_id)
        if not node:
            raise HTTPException(404, "unknown node")
        payload = _verified(body, node["public_key"])
        if payload.get("node_id") != node_id:
            raise HTTPException(403, "node may only report its own telemetry")
        telemetry = Telemetry.model_validate(payload.get("telemetry"))
        app.state.ledger.upsert_node(node_id, {
            **node, "telemetry": telemetry.model_dump(), "telemetry_at": payload["ts"],
        })
        return {"ok": True}

    @app.post("/schedule")
    async def schedule(task: TaskProfile):
        node_records = [
            {**node, "online": node["node_id"] in tunnels}
            for node in app.state.ledger.list_nodes()
        ]
        return choose_node(task, node_records).model_dump()

    @app.post("/runs")
    async def report_run(body: dict, request: Request):
        limiter.hit(request, "runs")
        node = app.state.ledger.get_node(body.get("node_id", ""))
        if not node:
            raise HTTPException(404, "unknown node")
        payload = _verified(body, node["public_key"])
        run = RunResult.model_validate(payload["run"])
        if run.node_id != node["node_id"]:
            raise HTTPException(403, "node may only report its own runs")
        app.state.ledger.add_run(wire_safe({**run.model_dump(), "reported_at": payload["ts"]}))
        sent = submitted_at.pop((run.node_id, run.job_id), None)
        observed = time.time() - sent if sent and not run.approval_id else None  # owner-approval waits excluded
        app.state.ledger.upsert_node(run.node_id, update_node_performance(node, run.model_dump(), observed_s=observed))
        audit.append("run.report", f"node:{run.node_id}", run.node_id, job_id=run.job_id, status=run.status,
                     sandbox=run.sandbox)
        return {"ok": True}

    @app.get("/runs")
    async def runs(limit: int = 50):
        return app.state.ledger.list_runs(limit)

    def _coding_key(plan_id: str) -> str:
        return f"coding:{plan_id}"

    @app.get("/coding-runs")
    async def coding_runs(limit: int = 25):
        return [item for item in app.state.ledger.list_sweeps(100)
                if item.get("kind") == "coding"][:min(max(limit, 1), 100)]

    @app.get("/coding-runs/{plan_id}")
    async def coding_run(plan_id: str):
        record = app.state.ledger.get_sweep(_coding_key(plan_id))
        if not record:
            raise HTTPException(404, "unknown coding run")
        return record

    @app.post("/coding-runs/{plan_id}")
    async def save_coding_run(plan_id: str, body: dict, request: Request):
        auth.check(request)
        limiter.hit(request, "sweep-write")
        if not plan_id or len(plan_id) > 64 or body.get("plan_id") not in (None, plan_id):
            raise HTTPException(422, "invalid coding plan id")
        if body.get("status") not in ("running", "completed", "failed", "needs-human", "cancelled"):
            raise HTTPException(422, "invalid coding run status")
        key = _coding_key(plan_id)
        existing = app.state.ledger.get_sweep(key) or {}
        record = {**existing, **body, "sweep_id": key, "plan_id": plan_id,
                  "kind": "coding", "updated_at": time.time()}
        record.setdefault("created_at", record["updated_at"])
        app.state.ledger.upsert_sweep(key, record)
        if not existing:
            audit.append("coding.create", f"coordinator@{client_ip(request)}", plan_id=plan_id,
                         repo=record.get("repo"))
        return record

    @app.post("/coding-runs/{plan_id}/events")
    async def add_coding_event(plan_id: str, body: dict, request: Request):
        auth.check(request)
        limiter.hit(request, "sweep-write")
        key = _coding_key(plan_id)
        if not app.state.ledger.get_sweep(key):
            raise HTTPException(404, "unknown coding run")
        if body.get("type") not in CODING_EVENT_TYPES:
            raise HTTPException(422, "invalid coding event type")
        stored = app.state.ledger.add_sweep_event(key, {**body, "plan_id": plan_id})
        if body["type"] == "coding-progress":  # live agent chatter: stored for the page, not hash-chained
            return stored
        audit.append(body["type"], f"coordinator@{client_ip(request)}",
                     node_id=str(body.get("node_id", "")), plan_id=plan_id,
                     task_id=body.get("task_id"), commit_sha=body.get("commit_sha"))
        return stored

    @app.get("/coding-runs/{plan_id}/events")
    async def coding_events(plan_id: str, after: int = 0, limit: int = 5000):
        key = _coding_key(plan_id)
        if not app.state.ledger.get_sweep(key):
            raise HTTPException(404, "unknown coding run")
        return app.state.ledger.list_sweep_events(key, after, min(max(limit, 1), 5000))

    @app.post("/sweeps/{sweep_id}")
    async def save_sweep(sweep_id: str, body: dict, request: Request):
        auth.check(request)
        limiter.hit(request, "sweep-write")
        if not sweep_id or len(sweep_id) > 64 or body.get("sweep_id") not in (None, sweep_id):
            raise HTTPException(422, "invalid sweep_id")
        if body.get("status") not in ("running", "completed", "partial", "failed"):
            raise HTTPException(422, "invalid sweep status")
        if len(json.dumps(body)) > 1_000_000:
            raise HTTPException(413, "sweep record too large")
        existing = app.state.ledger.get_sweep(sweep_id) or {}
        if not existing:
            audit.append("sweep.create", f"coordinator@{client_ip(request)}", sweep_id=sweep_id)
        record = {**existing, **body, "sweep_id": sweep_id, "updated_at": time.time()}
        record.setdefault("created_at", record["updated_at"])
        app.state.ledger.upsert_sweep(sweep_id, record)
        return record

    @app.get("/sweeps")
    async def sweeps(limit: int = 25):
        return app.state.ledger.list_sweeps(min(max(limit, 1), 100))

    @app.get("/sweeps/{sweep_id}")
    async def sweep(sweep_id: str):
        record = app.state.ledger.get_sweep(sweep_id)
        if not record:
            raise HTTPException(404, "unknown sweep")
        return record

    @app.post("/sweeps/{sweep_id}/events")
    async def add_sweep_event(sweep_id: str, body: dict, request: Request):
        auth.check(request)
        limiter.hit(request, "sweep-write")
        if not app.state.ledger.get_sweep(sweep_id):
            raise HTTPException(404, "unknown sweep")
        if body.get("type") not in SWEEP_EVENT_TYPES:
            raise HTTPException(422, "invalid sweep event type")
        if len(json.dumps(body)) > 256_000:
            raise HTTPException(413, "sweep event too large")
        stored = app.state.ledger.add_sweep_event(sweep_id, {**body, "sweep_id": sweep_id})
        for queue in tuple(sweep_subscribers[sweep_id]):
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(stored)
        return stored

    @app.get("/sweeps/{sweep_id}/events")
    async def sweep_events(sweep_id: str, after: int = 0, limit: int = 5000):
        if not app.state.ledger.get_sweep(sweep_id):
            raise HTTPException(404, "unknown sweep")
        return app.state.ledger.list_sweep_events(sweep_id, after, min(max(limit, 1), 5000))

    @app.get("/sweeps/{sweep_id}/stream")
    async def sweep_stream(sweep_id: str, request: Request, after: int = 0):
        if not app.state.ledger.get_sweep(sweep_id):
            raise HTTPException(404, "unknown sweep")

        async def events():
            queue: asyncio.Queue = asyncio.Queue(maxsize=256)
            sweep_subscribers[sweep_id].add(queue)
            cursor = after
            try:
                for event in app.state.ledger.list_sweep_events(sweep_id, after):
                    cursor = max(cursor, int(event["seq"]))
                    yield f"id: {event['seq']}\nevent: sweep\ndata: {json.dumps(event)}\n\n"
                while not await request.is_disconnected():
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15)
                    except asyncio.TimeoutError:
                        yield ": keep-alive\n\n"
                        continue
                    if int(event["seq"]) <= cursor:
                        continue
                    cursor = int(event["seq"])
                    yield f"id: {event['seq']}\nevent: sweep\ndata: {json.dumps(event)}\n\n"
            finally:
                sweep_subscribers[sweep_id].discard(queue)
                if not sweep_subscribers[sweep_id]:
                    sweep_subscribers.pop(sweep_id, None)

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/approvals")
    async def create_approval(body: dict, request: Request):
        limiter.hit(request, "approval-create")
        node = app.state.ledger.get_node(body.get("node_id", ""))
        if not node:
            raise HTTPException(404, "unknown node")
        payload = _verified(body, node["public_key"])
        approval = ApprovalRequest.model_validate(payload.get("approval"))
        if approval.node_id != node["node_id"] or approval.status != "pending":
            raise HTTPException(403, "node may only create its own pending approvals")
        paired = app.state.ledger.get_paired_device(approval.node_id)
        if paired and approval.approver_device_id != paired.get("device_id"):
            raise HTTPException(403, "node approval does not identify its paired device")
        existing = app.state.ledger.get_approval(approval.approval_id)
        if existing and existing.get("status") != "pending":
            raise HTTPException(409, "approval is already resolved")
        app.state.ledger.upsert_approval(approval.approval_id, approval.model_dump())
        audit.append("approval.create", f"node:{approval.node_id}", approval.node_id,
                     approval_id=approval.approval_id, job_id=approval.job_id)
        await _push_approval(approval)
        return approval.public_dump()

    @app.get("/approvals")
    async def approvals(limit: int = 100):
        return [_public_approval(record) for record in app.state.ledger.list_approvals(limit)]

    @app.get("/approvals/{approval_id}")
    async def approval(approval_id: str):
        record = app.state.ledger.get_approval(approval_id)
        if not record:
            raise HTTPException(404, "unknown approval")
        return _public_approval(record)

    @app.post("/approvals/{approval_id}/decision")
    async def decide_approval(approval_id: str, body: dict, request: Request):
        limiter.hit(request, "approval-decide", approval_id)
        record = app.state.ledger.get_approval(approval_id)
        if not record:
            raise HTTPException(404, "unknown approval")
        if record["status"] != "pending":
            raise HTTPException(409, "approval is already resolved")
        if time.time() >= float(record["expires_at"]):
            record.update({"status": "denied", "reason": "owner approval timed out", "decided_at": time.time()})
            app.state.ledger.upsert_approval(approval_id, record)
            raise HTTPException(410, "approval expired")
        device_id = record.get("approver_device_id", "")
        signed_decision, device_signature = body.get("signed_decision"), str(body.get("device_signature", ""))
        if device_id:
            device = app.state.ledger.get_paired_device(record["node_id"])
            if not device or device.get("device_id") != device_id or not isinstance(signed_decision, dict):
                raise HTTPException(401, "approval must be signed by the paired device")
            if not validate_decision_payload(signed_decision, approval_id, device_id):
                raise HTTPException(422, "invalid signed approval payload")
            if abs(time.time() - float(signed_decision["issued_at"])) > MAX_CLOCK_SKEW_S:
                raise HTTPException(401, "stale signed approval")
            if not verify_device_signature(device["public_jwk"], signed_decision, device_signature):
                raise HTTPException(401, "forged approval signature")
            if not app.state.ledger.consume_device_nonce(device_id, signed_decision["nonce"]):
                raise HTTPException(409, "replayed approval signature")
            decision, raw_limits = signed_decision["decision"], signed_decision.get("limits") or {}
            reason = signed_decision.get("reason", "")
        else:
            supplied = hashlib.sha256(str(body.get("token", "")).encode()).hexdigest()
            if not secrets.compare_digest(supplied, record.get("token_sha256", "")):
                audit.append("auth.denied", f"web@{client_ip(request)}", record.get("node_id", ""),
                             reason="bad owner approval token", approval_id=approval_id)
                raise HTTPException(401, "invalid owner approval token")
            decision, raw_limits, reason = body.get("decision"), body.get("limits") or {}, body.get("reason", "")
        if decision not in ("approved", "denied"):
            raise HTTPException(422, "decision must be approved or denied")
        limits = ApprovalLimits.model_validate(raw_limits)
        requested = {"cpus": record["cpus"], "mem_gb": record["mem_gb"], "timeout_s": record["timeout_s"]}
        for key, value in limits.model_dump(exclude_none=True).items():
            if value > requested[key]:
                raise HTTPException(422, f"{key} limit cannot exceed the submitted request")
        has_limits = bool(limits.model_dump(exclude_none=True))
        record.update({
            "status": ("denied" if decision == "denied" else
                       "approved-with-limits" if has_limits else "approved"),
            "limits": limits.model_dump(), "reason": str(reason)[:500],
            "decided_at": time.time(),
            "signed_decision": signed_decision or {}, "device_signature": device_signature if device_id else "",
        })
        app.state.ledger.upsert_approval(approval_id, record)
        audit.append("approval.decide", f"owner@{client_ip(request)}", record.get("node_id", ""),
                     approval_id=approval_id, status=record["status"], limits=record["limits"])
        return _public_approval(record)

    @app.get("/audit")
    async def audit_log(node_id: str | None = None, after: int = 0, limit: int = 500):
        return app.state.ledger.list_audit(after, min(max(limit, 1), 5000), node_id)

    @app.get("/audit/verify")
    async def audit_verify():
        return audit.verify()

    @app.post("/nodes/{node_id}/control")  # registered before the relay catch-all route
    async def node_control(node_id: str, body: dict, request: Request):
        """Owner kill switch from the web app. The hub checks the owner token, and the node checks it again."""
        limiter.hit(request, "control", node_id)
        node = app.state.ledger.get_node(node_id)
        if not node:
            raise HTTPException(404, "unknown node")
        action, token = body.get("action"), str(body.get("token", ""))
        if action not in ("pause", "resume", "update-limits"):
            raise HTTPException(422, "action must be pause, resume, or update-limits")
        expected = node.get("owner_token_sha256", "")
        if not expected or not secrets.compare_digest(hashlib.sha256(token.encode()).hexdigest(), expected):
            audit.append("auth.denied", f"web@{client_ip(request)}", node_id, reason=f"bad owner token for {action}")
            raise HTTPException(401, "invalid owner token (set approval_token in the node's grant.json)")
        tunnel = tunnels.get(node_id)
        limits = body.get("limits") or {}
        if action == "update-limits":
            allowed = {"max_job_seconds", "max_cpus", "max_mem_gb", "max_jobs_per_day"}
            if not limits or set(limits) - allowed or any(not isinstance(v, (int, float)) or v <= 0 for v in limits.values()):
                raise HTTPException(422, "limits must contain positive supported values")
        if tunnel:
            await tunnel.send({"type": "control", "action": action, "token": token, "limits": limits})
        if action == "update-limits":
            node["grant"] = {**(node.get("grant") or {}), **limits}
            app.state.ledger.upsert_node(node_id, node)
        audit.append(f"node.{action}", f"owner@{client_ip(request)}", node_id,
                     delivered=bool(tunnel), limits=limits if action == "update-limits" else None)
        return {"ok": True, "action": action, "delivered": bool(tunnel), "limits": limits}

    @app.websocket("/ws/{node_id}")
    async def tunnel_ws(ws: WebSocket, node_id: str):
        await ws.accept()
        node = app.state.ledger.get_node(node_id)
        nonce = secrets.token_hex(16)
        await ws.send_text(json.dumps({"type": "challenge", "nonce": nonce}))
        try:
            auth = json.loads(await asyncio.wait_for(ws.receive_text(), 10))
        except (asyncio.TimeoutError, WebSocketDisconnect, json.JSONDecodeError):
            await ws.close(code=4001)
            return
        if not node or not verify(node["public_key"], {"nonce": nonce, "node_id": node_id}, auth.get("signature", "")):
            await ws.close(code=4003)
            return
        tunnel = Tunnel(ws)
        tunnels[node_id] = tunnel
        await tunnel.send({"type": "ready"})
        try:
            while True:
                frame = json.loads(await ws.receive_text())
                q = tunnel.pending.get(frame.get("id", ""))
                if q:
                    await q.put(frame)
        except WebSocketDisconnect:
            pass
        finally:
            if tunnels.get(node_id) is tunnel:
                del tunnels[node_id]
            for q in tunnel.pending.values():
                await q.put({"type": "error", "message": "node disconnected"})

    @app.api_route("/nodes/{node_id}/{path:path}", methods=["GET", "POST"])
    async def relay(node_id: str, path: str, request: Request):
        if request.method == "POST":  # job submission; Agent Card GETs stay public
            auth.check(request)
            limiter.hit(request, "submit")
        tunnel = tunnels.get(node_id)
        if not tunnel:
            raise HTTPException(503, f"node {node_id} is offline")
        rid = uuid.uuid4().hex
        raw_body = await request.body()
        if request.method == "POST":
            try:
                rpc_body = json.loads(raw_body)
                rpc_method = rpc_body.get("method", "")
            except (ValueError, AttributeError):
                rpc_body, rpc_method = None, ""
            if job_id := _find_job_id(rpc_body):  # hub-side clock for this job's speed (see /runs)
                submitted_at[(node_id, job_id)] = time.time()
            audit.append("relay.submit", f"coordinator@{client_ip(request)}", node_id, path="/" + path,
                         rpc_method=rpc_method, body_sha256=hashlib.sha256(raw_body).hexdigest())
        q: asyncio.Queue = asyncio.Queue()
        tunnel.pending[rid] = q
        await tunnel.send({
            "type": "request", "id": rid, "method": request.method,
            "path": "/" + path + (f"?{request.url.query}" if request.url.query else ""),
            "headers": {k: v for k, v in request.headers.items() if k.lower() not in HOP_HEADERS},
            "body": base64.b64encode(raw_body).decode()})
        first = await q.get()
        if first["type"] != "start":
            tunnel.pending.pop(rid, None)
            raise HTTPException(502, first.get("message", "relay error"))

        async def body():
            try:
                while (frame := await q.get())["type"] == "chunk":
                    yield base64.b64decode(frame["data"])
            finally:
                tunnel.pending.pop(rid, None)

        headers = {k: v for k, v in first["headers"].items() if k.lower() not in HOP_HEADERS}
        return StreamingResponse(body(), status_code=first["status"], headers=headers)

    return app
# run: uvicorn hub.app:create_app --factory --host 0.0.0.0 --port 8080
