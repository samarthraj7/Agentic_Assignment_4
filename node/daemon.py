"""Node daemon: serves the local A2A server, registers with the hub, and keeps an outbound,
authenticated WebSocket tunnel so the hub can relay A2A traffic to this machine behind NAT.

Run: python -m node.daemon   (env: HUB_URL, NODE_NAME, MESH_HOME)
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import os
import secrets
import socket
import time
import uuid
from pathlib import Path

import httpx
import uvicorn
import websockets
from google.protobuf.json_format import MessageToDict

from node.a2a_server import RPC_PATH, MeshNodeExecutor, build_app
from node.agent_card import build_agent_card, detect_capabilities
from node.guardian import Guardian
from node.guardian.local_llm import OllamaGuard
from node.coding.runner import execute_coding_task
from node.coding.workspace import WorkspaceManager
from node.telemetry import collect_telemetry, load_simulated_profile
from shared.schemas import (ApprovalRequest, CodingTask, Grant, JobManifest, RunResult, Telemetry,
                            VerificationNote, wire_safe)
from shared.device_approval import validate_decision_payload, verify_device_signature
from shared.card_trust import sign_card
from shared.signing import load_or_create_key, node_id_for, public_b64, sign

log = logging.getLogger("mesh.node")
DEFAULT_GRANT = {"owner": "", "allowed_images": ["python:3.12-slim", "experimentmesh/torch-cpu:0.1"],
                 "max_job_seconds": 1800, "max_cpus": 2.0, "max_mem_gb": 4.0, "max_jobs_per_day": 50,
                 "require_approval": False, "approval_token": "", "coding": False, "coding_agents": [],
                 "allowed_repos": [], "require_coding_approval": True, "max_coding_task_seconds": 900,
                 "max_coding_diff_bytes": 256000}


def load_grant(home: Path, owner: str) -> Grant:
    home.mkdir(parents=True, exist_ok=True)
    path = home / "grant.json"
    if not path.exists():  # first run: write a conservative default the owner can edit
        path.write_text(json.dumps({**DEFAULT_GRANT, "owner": owner}, indent=2))
    return Grant.model_validate_json(path.read_text())


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def verify_paired_decision(approval: ApprovalRequest, paired_device: dict, used_nonces: set[str]) -> tuple[bool, str]:
    payload = approval.signed_decision
    device_id = paired_device.get("device_id", "")
    if approval.approver_device_id != device_id or not validate_decision_payload(payload, approval.approval_id, device_id):
        return False, "approval payload does not match the paired device or request"
    if not verify_device_signature(paired_device.get("public_jwk", {}), payload, approval.device_signature):
        return False, "approval signature was not made by the paired device"
    nonce = payload["nonce"]
    if nonce in used_nonces:
        return False, "approval signature was replayed"
    expected = ("denied" if payload["decision"] == "denied" else
                "approved-with-limits" if any(value is not None for value in approval.limits.model_dump().values())
                else "approved")
    if approval.status != expected:
        return False, "signed decision does not match the hub's approval status"
    used_nonces.add(nonce)
    return True, "paired-device signature verified"


class NodeDaemon:
    def __init__(self, hub_url: str, name: str, home: Path):
        home.mkdir(parents=True, exist_ok=True)
        self.hub_url, self.name = hub_url.rstrip("/"), name
        self.home = home
        self.pause_file = home / "paused"  # kill switch: owner runs `mesh pause` (local) or uses the web app
        self.executor: MeshNodeExecutor | None = None
        self.key = load_or_create_key(home / "node_key.pem")
        self.pub = public_b64(self.key)
        self.node_id = node_id_for(self.pub)
        self.grant = load_grant(home, name)
        self.paired_device_path = home / "paired_device.json"
        self.paired_device = (json.loads(self.paired_device_path.read_text())
                              if self.paired_device_path.exists() else None)
        self.used_approval_nonces: set[str] = set()
        self.owner_token_sha256 = (hashlib.sha256(self.grant.approval_token.encode()).hexdigest()
                                   if self.grant.approval_token else "")
        self.simulated = load_simulated_profile(os.environ.get("MESH_SIM_PROFILE"))
        self.caps = self.simulated.capabilities if self.simulated else detect_capabilities()
        self.card = sign_card(build_agent_card(name, f"{self.hub_url}/nodes/{self.node_id}{RPC_PATH}", self.caps,
                                               self.grant.coding_agents),
                              self.key, self.node_id)
        self.local_port = _free_port()
        self.http = httpx.AsyncClient(timeout=None)
        self.telemetry_interval = max(1.0, float(os.environ.get("MESH_TELEMETRY_INTERVAL", "5")))

    def _signed(self, payload: dict) -> dict:
        payload = {**payload, "ts": time.time()}
        return {"payload": payload, "signature": sign(self.key, payload)}

    async def register(self) -> None:
        body = self._signed({"node_id": self.node_id, "public_key": self.pub, "name": self.name,
                             "capabilities": self.caps.model_dump(), "card": MessageToDict(self.card),
                             "owner_token_sha256": self.owner_token_sha256,
                             "grant": self.grant.model_dump(exclude={"approval_token"})})
        r = await self.http.post(f"{self.hub_url}/register", json=body)
        r.raise_for_status()
        log.info("registered node %s (%s) with hub", self.node_id, self.name)

    async def report(self, run: RunResult) -> None:
        try:
            r = await self.http.post(f"{self.hub_url}/runs",
                                     json={"node_id": self.node_id, **self._signed({"run": wire_safe(run.model_dump())})})
            r.raise_for_status()
        except httpx.HTTPError as e:  # ponytail: drop on failure; a local outbox lands with failover (week 3)
            log.warning("could not report run %s: %s", run.job_id, e)

    async def report_telemetry(self, telemetry: Telemetry) -> None:
        body = self._signed({"node_id": self.node_id, "telemetry": telemetry.model_dump()})
        r = await self.http.post(f"{self.hub_url}/nodes/{self.node_id}/telemetry", json=body)
        r.raise_for_status()

    async def request_approval(self, job: JobManifest, on_created) -> ApprovalRequest:
        now = time.time()
        approval = ApprovalRequest(
            approval_id=uuid.uuid4().hex, job_id=job.job_id, node_id=self.node_id, node_name=self.name,
            image=job.image, cpus=job.cpus, mem_gb=job.mem_gb, timeout_s=job.timeout_s,
            code_sha256=hashlib.sha256(json.dumps(
                job.files, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
            created_at=now, expires_at=now + float(os.environ.get("MESH_APPROVAL_TIMEOUT", "900")),
            token_sha256=hashlib.sha256(self.grant.approval_token.encode()).hexdigest(),
            approver_device_id=(getattr(self, "paired_device", None) or {}).get("device_id", ""),
        )
        response = await self.http.post(
            f"{self.hub_url}/approvals",
            json={"node_id": self.node_id, **self._signed({"approval": approval.model_dump()})},
        )
        response.raise_for_status()
        await on_created(approval)
        interval = max(0.05, float(os.environ.get("MESH_APPROVAL_POLL_INTERVAL", "1")))
        while time.time() < approval.expires_at:
            response = await self.http.get(f"{self.hub_url}/approvals/{approval.approval_id}")
            response.raise_for_status()
            current = ApprovalRequest.model_validate(response.json())
            if current.status != "pending":
                if getattr(self, "paired_device", None):
                    ok, reason = verify_paired_decision(current, self.paired_device,
                                                        getattr(self, "used_approval_nonces", set()))
                    if not ok:
                        return current.model_copy(update={"status": "denied", "reason": reason})
                return current
            await asyncio.sleep(interval)
        with contextlib.suppress(httpx.HTTPError):
            await self.http.post(f"{self.hub_url}/approvals/{approval.approval_id}/decision", json={
                "decision": "denied", "token": self.grant.approval_token,
                "reason": "owner approval timed out",
            })
        return approval.model_copy(update={"status": "denied", "reason": "owner approval timed out"})

    async def request_coding_approval(self, task: CodingTask, on_created) -> ApprovalRequest:
        """Reuse the existing owner-token approval channel for every coding task."""
        now = time.time()
        approval = ApprovalRequest(
            approval_id=uuid.uuid4().hex, job_id=task.task_id, node_id=self.node_id, node_name=self.name,
            image=f"coding:{task.agent}", cpus=0, mem_gb=0, timeout_s=task.timeout_s,
            code_sha256=hashlib.sha256(task.model_dump_json().encode()).hexdigest(),
            created_at=now, expires_at=now + float(os.environ.get("MESH_APPROVAL_TIMEOUT", "900")),
            token_sha256=hashlib.sha256(self.grant.approval_token.encode()).hexdigest(),
            kind="coding-task", repo=task.repo, title=task.title, agent=task.agent,
            approver_device_id=(getattr(self, "paired_device", None) or {}).get("device_id", ""),
        )
        response = await self.http.post(
            f"{self.hub_url}/approvals",
            json={"node_id": self.node_id, **self._signed({"approval": approval.model_dump()})},
        )
        response.raise_for_status()
        await on_created(approval)
        interval = max(0.05, float(os.environ.get("MESH_APPROVAL_POLL_INTERVAL", "1")))
        while time.time() < approval.expires_at:
            response = await self.http.get(f"{self.hub_url}/approvals/{approval.approval_id}")
            response.raise_for_status()
            current = ApprovalRequest.model_validate(response.json())
            if current.status != "pending":
                if getattr(self, "paired_device", None):
                    ok, reason = verify_paired_decision(current, self.paired_device,
                                                        getattr(self, "used_approval_nonces", set()))
                    if not ok:
                        return current.model_copy(update={"status": "denied", "reason": reason})
                return current
            await asyncio.sleep(interval)
        return approval.model_copy(update={"status": "denied", "reason": "owner approval timed out"})

    @property
    def paused(self) -> bool:
        return self.pause_file.exists()

    def set_paused(self, paused: bool, by: str) -> None:
        if paused:
            self.pause_file.write_text(f"paused by {by} at {time.time()}\n")
            stopped = self.executor.stop_all() if self.executor else 0
            log.warning("KILL SWITCH engaged by %s: refusing new jobs, stopped %d running", by, stopped)
        else:
            self.pause_file.unlink(missing_ok=True)
            log.info("kill switch released by %s", by)

    def handle_control(self, frame: dict) -> bool:
        """Remote pause/resume relayed by the hub. The node re-checks the owner token itself, so a
        compromised hub cannot pause or (worse) resume this machine."""
        token = str(frame.get("token", ""))
        if not self.owner_token_sha256 or not secrets.compare_digest(
                hashlib.sha256(token.encode()).hexdigest(), self.owner_token_sha256):
            log.warning("rejected control frame with bad owner token")
            return False
        if frame.get("action") == "update-limits":
            allowed = {"max_job_seconds", "max_cpus", "max_mem_gb", "max_jobs_per_day"}
            updates = {key: value for key, value in (frame.get("limits") or {}).items() if key in allowed}
            try:
                updated = Grant.model_validate({**self.grant.model_dump(), **updates})
            except (ValueError, TypeError):
                return False
            self.grant = updated
            (self.home / "grant.json").write_text(updated.model_dump_json(indent=2))
            if self.executor:
                self.executor.grant = updated
            log.info("owner updated node limits from web")
            return True
        if frame.get("action") not in ("pause", "resume"):
            return False
        self.set_paused(frame["action"] == "pause", by="owner (web)")
        return True

    def _live_telemetry(self) -> Telemetry:
        return collect_telemetry(self.caps, self.simulated).model_copy(
            update={"paused": self.paused, "coding_agents": self.grant.coding_agents})

    async def _grant_watch(self) -> None:
        path = self.home / "grant.json"
        last = path.stat().st_mtime_ns if path.exists() else 0
        while True:
            await asyncio.sleep(1)
            try:
                current = path.stat().st_mtime_ns
                if current == last:
                    continue
                updated = load_grant(self.home, self.name)
            except (OSError, ValueError) as exc:
                log.warning("grant reload failed; keeping last valid policy: %s", exc)
                continue
            last = current
            self.grant = updated
            self.owner_token_sha256 = (hashlib.sha256(updated.approval_token.encode()).hexdigest()
                                       if updated.approval_token else "")
            if self.executor:
                self.executor.grant = updated
            self.card = sign_card(
                build_agent_card(self.name, f"{self.hub_url}/nodes/{self.node_id}{RPC_PATH}",
                                 self.caps, updated.coding_agents),
                self.key, self.node_id)
            with contextlib.suppress(OSError, httpx.HTTPError):
                await self.register()
                await self.report_telemetry(self._live_telemetry())
            log.info("reloaded owner grant; coding agents=%s", updated.coding_agents)

    async def _pairing_watch(self) -> None:
        last = self.paired_device_path.stat().st_mtime_ns if self.paired_device_path.exists() else 0
        while True:
            await asyncio.sleep(1)
            try:
                current = self.paired_device_path.stat().st_mtime_ns if self.paired_device_path.exists() else 0
                if current == last:
                    continue
                self.paired_device = (json.loads(self.paired_device_path.read_text()) if current else None)
                last = current
                log.info("reloaded paired approval device %s", (self.paired_device or {}).get("device_id", "none"))
            except (OSError, ValueError) as exc:
                log.warning("paired device reload failed; keeping last valid device: %s", exc)

    async def _pause_watch(self) -> None:
        last = self.paused
        while True:
            now = self.paused
            if now and self.executor:
                self.executor.stop_all()  # also catches `mesh pause` run from another terminal
            if now != last:
                last = now
                with contextlib.suppress(OSError, httpx.HTTPError):
                    await self.report_telemetry(self._live_telemetry())  # scheduler sees it immediately
            await asyncio.sleep(0.3)

    async def _telemetry_loop(self) -> None:
        while True:
            try:
                await self.report_telemetry(self._live_telemetry())
            except (OSError, httpx.HTTPError) as e:
                log.warning("telemetry report failed: %s", e)
            await asyncio.sleep(self.telemetry_interval)

    async def _forward(self, frame: dict, send) -> None:
        rid = frame["id"]
        try:
            async with self.http.stream(frame["method"], f"http://127.0.0.1:{self.local_port}{frame['path']}",
                                        headers=frame["headers"], content=base64.b64decode(frame["body"])) as resp:
                await send({"type": "start", "id": rid, "status": resp.status_code, "headers": dict(resp.headers)})
                async for chunk in resp.aiter_raw():
                    await send({"type": "chunk", "id": rid, "data": base64.b64encode(chunk).decode()})
            await send({"type": "end", "id": rid})
        except Exception as e:
            await send({"type": "error", "id": rid, "message": str(e)})

    async def tunnel_once(self) -> None:
        ws_url = self.hub_url.replace("http", "ws", 1) + f"/ws/{self.node_id}"
        async with websockets.connect(ws_url, max_size=None) as ws:
            lock = asyncio.Lock()

            async def send(f: dict) -> None:
                async with lock:
                    await ws.send(json.dumps(f))

            challenge = json.loads(await ws.recv())
            await send({"type": "auth", "signature": sign(self.key, {"nonce": challenge["nonce"], "node_id": self.node_id})})
            if json.loads(await ws.recv()).get("type") != "ready":
                raise ConnectionError("hub rejected tunnel auth")
            log.info("tunnel up: %s", ws_url)
            telemetry_task = asyncio.create_task(self._telemetry_loop())
            tasks = set()
            try:
                async for raw in ws:
                    frame = json.loads(raw)
                    if frame.get("type") == "control":
                        self.handle_control(frame)
                    elif frame.get("type") == "request":
                        t = asyncio.create_task(self._forward(frame, send))
                        tasks.add(t)
                        t.add_done_callback(tasks.discard)
            finally:
                telemetry_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await telemetry_task

    async def run(self) -> None:
        ollama = OllamaGuard.from_env()
        guardian = Guardian(
            self.node_id, self.caps,
            telemetry=lambda: collect_telemetry(self.caps, self.simulated),
            simulated=self.simulated,
            local_scan=ollama.scan if ollama else None,
        )

        def sign_note(note: VerificationNote) -> VerificationNote:
            return note.model_copy(update={"signature": sign(self.key, note.signing_payload())})

        executor = self.executor = MeshNodeExecutor(
            self.node_id, self.grant, report=self.report, guardian=guardian, sign_note=sign_note,
            request_approval=self.request_approval, is_paused=lambda: self.paused,
            request_coding_approval=self.request_coding_approval,
            run_coding=lambda task, stop, progress=None: execute_coding_task(
                task, self.node_id, self.grant, WorkspaceManager(self.home / "workspaces"), stop_event=stop,
                on_progress=progress))
        pause_watch = asyncio.create_task(self._pause_watch())
        grant_watch = asyncio.create_task(self._grant_watch())
        pairing_watch = asyncio.create_task(self._pairing_watch())
        server = uvicorn.Server(uvicorn.Config(build_app(self.card, executor), host="127.0.0.1",
                                               port=self.local_port, log_level="warning"))
        serve = asyncio.create_task(server.serve())
        backoff = 1
        try:
            while True:
                try:
                    await self.register()
                    await self.tunnel_once()
                    backoff = 1
                except (OSError, httpx.HTTPError, websockets.WebSocketException, ConnectionError) as e:
                    log.warning("hub unreachable (%s); retrying in %ss", e, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)
        finally:
            pause_watch.cancel()
            grant_watch.cancel()
            pairing_watch.cancel()
            server.should_exit = True
            await serve


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    daemon = NodeDaemon(os.environ.get("HUB_URL", "http://127.0.0.1:8080"),
                        os.environ.get("NODE_NAME", socket.gethostname().split(".")[0]),
                        Path(os.environ.get("MESH_HOME", Path.home() / ".experimentmesh")))
    asyncio.run(daemon.run())


if __name__ == "__main__":
    main()
