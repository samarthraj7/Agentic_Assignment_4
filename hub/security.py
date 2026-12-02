"""Hub-side guardrails: coordinator authentication, per-client rate limits, and a hash-chained audit log.

Coordinator auth: when MESH_HUB_TOKEN is set, every coordinator write (sweep records/events) and every job
submission relayed to a node must carry `Authorization: Bearer <token>`. When it is unset, the hub accepts
those writes from loopback only, which keeps one-laptop development frictionless and fails closed anywhere
else (e.g. Cloud Run, where the variable must be set).

Rate limits are in-memory sliding windows keyed by (client, group).
ponytail: per-process state; correct for the single hub instance we deploy (max-instances=1). Move the
counters to Redis/Firestore if the hub is ever scaled out.

Audit log: append-only entries, each carrying the SHA-256 of the previous entry, so editing or deleting any
stored entry breaks verification from that point on.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

LOOPBACK = {"127.0.0.1", "::1", "localhost"}
GENESIS = "0" * 64

# requests per minute, per (client, group)
RATE_LIMITS = {
    "register": 20, "telemetry": 240, "runs": 240, "approval-create": 60,
    "approval-decide": 10,  # owner-token guessing is throttled hard
    "sweep-write": 2000,    # coordinators stream every metric as an event
    "submit": 120, "control": 20, "plan-create": 20, "plan-decision": 40,
}


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


class CoordinatorAuth:
    def __init__(self, token: str | None = None):
        self.token = token if token is not None else os.environ.get("MESH_HUB_TOKEN") or None

    def check(self, request: Request) -> None:
        if self.token is None:
            if client_ip(request) not in LOOPBACK:
                raise HTTPException(401, "hub has no MESH_HUB_TOKEN; coordinator writes allowed from loopback only")
            return
        supplied = request.headers.get("authorization", "")
        if not secrets.compare_digest(supplied.encode(), f"Bearer {self.token}".encode()):
            raise HTTPException(401, "missing or invalid coordinator token")


class RateLimiter:
    def __init__(self, limits: dict[str, int] | None = None, window_s: float = 60.0):
        self.limits = {**RATE_LIMITS, **(limits or {})}
        self.window = window_s
        self._hits: dict[tuple[str, str], deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, request: Request, group: str, key: str = "") -> None:
        now = time.monotonic()
        bucket_key = (f"{client_ip(request)}|{key}", group)
        with self._lock:
            hits = self._hits[bucket_key]
            while hits and now - hits[0] > self.window:
                hits.popleft()
            if len(hits) >= self.limits[group]:
                raise HTTPException(429, f"rate limit: {self.limits[group]} {group} requests/min")
            hits.append(now)


def _entry_hash(entry: dict) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class AuditLog:
    def __init__(self, ledger):
        self.ledger = ledger
        self._lock = threading.Lock()

    def append(self, action: str, actor: str, node_id: str = "", **details) -> dict:
        with self._lock:
            last = self.ledger.last_audit()
            entry = {"seq": (last["seq"] + 1) if last else 1, "ts": time.time(), "action": action,
                     "actor": actor, "node_id": node_id, "details": details,
                     "prev_hash": last["hash"] if last else GENESIS}
            entry["hash"] = _entry_hash(entry)
            self.ledger.add_audit(entry)
            return entry

    def verify(self) -> dict:
        prev, count = GENESIS, 0
        for entry in self.ledger.list_audit(after=0, limit=10**9):
            count += 1
            if entry.get("prev_hash") != prev or entry.get("hash") != _entry_hash(entry):
                return {"ok": False, "entries": count, "broken_at": entry.get("seq")}
            prev = entry["hash"]
        return {"ok": True, "entries": count, "head": prev}
