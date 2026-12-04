"""Durable system of record for nodes and runs.

SQLite (on a mounted volume) for the local Docker topology; Firestore for Cloud Run, where the instance
filesystem is ephemeral. Select with MESH_LEDGER=sqlite|firestore.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time


class SqliteLedger:
    def __init__(self, path: str):
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock, self._db:
            self._db.execute("CREATE TABLE IF NOT EXISTS nodes (node_id TEXT PRIMARY KEY, data TEXT, updated REAL)")
            self._db.execute("CREATE TABLE IF NOT EXISTS runs (job_id TEXT, node_id TEXT, data TEXT, created REAL)")
            self._db.execute("CREATE TABLE IF NOT EXISTS approvals (approval_id TEXT PRIMARY KEY, data TEXT, updated REAL)")
            self._db.execute("CREATE TABLE IF NOT EXISTS sweeps (sweep_id TEXT PRIMARY KEY, data TEXT, updated REAL)")
            self._db.execute("CREATE TABLE IF NOT EXISTS plans (thread_id TEXT PRIMARY KEY, data TEXT, updated REAL)")
            self._db.execute("""CREATE TABLE IF NOT EXISTS sweep_events
                              (seq INTEGER PRIMARY KEY AUTOINCREMENT, sweep_id TEXT, data TEXT, created REAL)""")
            self._db.execute("CREATE TABLE IF NOT EXISTS audit (seq INTEGER PRIMARY KEY, node_id TEXT, data TEXT)")

    def upsert_node(self, node_id: str, record: dict) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO nodes VALUES (?, ?, ?)", (node_id, json.dumps(record), time.time()))

    def get_node(self, node_id: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT data FROM nodes WHERE node_id = ?", (node_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def list_nodes(self) -> list[dict]:
        with self._lock:
            return [json.loads(r[0]) for r in self._db.execute("SELECT data FROM nodes ORDER BY updated DESC")]

    def add_run(self, run: dict) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT INTO runs VALUES (?, ?, ?, ?)",
                             (run["job_id"], run["node_id"], json.dumps(run), time.time()))

    def list_runs(self, limit: int = 50) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT data FROM runs ORDER BY created DESC LIMIT ?", (limit,))
            return [json.loads(r[0]) for r in rows]

    def upsert_approval(self, approval_id: str, record: dict) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO approvals VALUES (?, ?, ?)",
                             (approval_id, json.dumps(record), time.time()))

    def get_approval(self, approval_id: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT data FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def list_approvals(self, limit: int = 100) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT data FROM approvals ORDER BY updated DESC LIMIT ?", (limit,))
            return [json.loads(r[0]) for r in rows]

    def upsert_sweep(self, sweep_id: str, record: dict) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO sweeps VALUES (?, ?, ?)",
                             (sweep_id, json.dumps(record), time.time()))

    def get_sweep(self, sweep_id: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT data FROM sweeps WHERE sweep_id = ?", (sweep_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def list_sweeps(self, limit: int = 25) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT data FROM sweeps ORDER BY updated DESC LIMIT ?", (limit,))
            return [json.loads(r[0]) for r in rows]

    def upsert_plan(self, thread_id: str, record: dict) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO plans VALUES (?, ?, ?)",
                             (thread_id, json.dumps(record), time.time()))

    def get_plan(self, thread_id: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT data FROM plans WHERE thread_id = ?", (thread_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def list_plans(self, limit: int = 25) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT data FROM plans ORDER BY updated DESC LIMIT ?", (limit,))
            return [json.loads(r[0]) for r in rows]

    def add_sweep_event(self, sweep_id: str, event: dict) -> dict:
        created = time.time()
        with self._lock, self._db:
            cursor = self._db.execute("INSERT INTO sweep_events (sweep_id, data, created) VALUES (?, ?, ?)",
                                      (sweep_id, json.dumps(event), created))
            seq = cursor.lastrowid
        return {**event, "seq": seq, "created_at": created}

    def list_sweep_events(self, sweep_id: str, after: int = 0, limit: int = 5000) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT seq, data, created FROM sweep_events WHERE sweep_id = ? AND seq > ? ORDER BY seq LIMIT ?",
                (sweep_id, after, limit),
            )
            return [{**json.loads(data), "seq": seq, "created_at": created} for seq, data, created in rows]

    # Append-only audit log; the hash chain itself is computed in hub/security.py.
    def add_audit(self, entry: dict) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT INTO audit VALUES (?, ?, ?)", (entry["seq"], entry["node_id"], json.dumps(entry)))

    def last_audit(self) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT data FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
        return json.loads(row[0]) if row else None

    def list_audit(self, after: int = 0, limit: int = 500, node_id: str | None = None) -> list[dict]:
        sql, args = "SELECT data FROM audit WHERE seq > ?", [after]
        if node_id:
            sql, args = sql + " AND node_id = ?", args + [node_id]
        with self._lock:
            return [json.loads(r[0]) for r in self._db.execute(sql + " ORDER BY seq LIMIT ?", (*args, limit))]


class FirestoreLedger:
    def __init__(self):
        from google.cloud import firestore  # honours FIRESTORE_EMULATOR_HOST for local testing
        self._db = firestore.Client()

    def upsert_node(self, node_id: str, record: dict) -> None:
        self._db.collection("nodes").document(node_id).set({**record, "_updated": time.time()})

    def get_node(self, node_id: str) -> dict | None:
        snap = self._db.collection("nodes").document(node_id).get()
        return {k: v for k, v in snap.to_dict().items() if k != "_updated"} if snap.exists else None

    def list_nodes(self) -> list[dict]:
        return [{k: v for k, v in d.to_dict().items() if k != "_updated"}
                for d in self._db.collection("nodes").stream()]

    def add_run(self, run: dict) -> None:
        self._db.collection("runs").document(f"{run['job_id']}-{run['node_id']}").set({**run, "_created": time.time()})

    def list_runs(self, limit: int = 50) -> list[dict]:
        from google.cloud import firestore
        q = self._db.collection("runs").order_by("_created", direction=firestore.Query.DESCENDING).limit(limit)
        return [{k: v for k, v in d.to_dict().items() if k != "_created"} for d in q.stream()]

    def upsert_approval(self, approval_id: str, record: dict) -> None:
        self._db.collection("approvals").document(approval_id).set({**record, "_updated": time.time()})

    def get_approval(self, approval_id: str) -> dict | None:
        snap = self._db.collection("approvals").document(approval_id).get()
        return {k: v for k, v in snap.to_dict().items() if k != "_updated"} if snap.exists else None

    def list_approvals(self, limit: int = 100) -> list[dict]:
        from google.cloud import firestore
        query = (self._db.collection("approvals").order_by(
            "_updated", direction=firestore.Query.DESCENDING).limit(limit))
        return [{k: v for k, v in doc.to_dict().items() if k != "_updated"} for doc in query.stream()]

    def upsert_sweep(self, sweep_id: str, record: dict) -> None:
        self._db.collection("sweeps").document(sweep_id).set({**record, "_updated": time.time()})

    def get_sweep(self, sweep_id: str) -> dict | None:
        snap = self._db.collection("sweeps").document(sweep_id).get()
        return {k: v for k, v in snap.to_dict().items() if k != "_updated"} if snap.exists else None

    def list_sweeps(self, limit: int = 25) -> list[dict]:
        from google.cloud import firestore
        query = (self._db.collection("sweeps").order_by(
            "_updated", direction=firestore.Query.DESCENDING).limit(limit))
        return [{k: v for k, v in doc.to_dict().items() if k != "_updated"} for doc in query.stream()]

    def upsert_plan(self, thread_id: str, record: dict) -> None:
        self._db.collection("plans").document(thread_id).set({**record, "_updated": time.time()})

    def get_plan(self, thread_id: str) -> dict | None:
        snap = self._db.collection("plans").document(thread_id).get()
        return {k: v for k, v in snap.to_dict().items() if k != "_updated"} if snap.exists else None

    def list_plans(self, limit: int = 25) -> list[dict]:
        from google.cloud import firestore
        query = (self._db.collection("plans").order_by(
            "_updated", direction=firestore.Query.DESCENDING).limit(limit))
        return [{k: v for k, v in doc.to_dict().items() if k != "_updated"} for doc in query.stream()]

    def add_sweep_event(self, sweep_id: str, event: dict) -> dict:
        created = time.time()
        ref = self._db.collection("sweep_events").document()
        # Firestore document IDs provide a stable cursor for persisted history; timestamp orders the stream.
        stored = {**event, "seq": time.time_ns(), "created_at": created, "sweep_id": sweep_id}
        ref.set(stored)
        return stored

    def list_sweep_events(self, sweep_id: str, after: int = 0, limit: int = 5000) -> list[dict]:
        # Equality-only query: an equality + range + order_by query needs a composite index, and without one
        # Firestore rejects it (the live dashboard's event history returned 500 on 2026-12-04).
        # ponytail: filters and sorts one sweep's events in memory; add the composite index if sweeps grow huge.
        docs = self._db.collection("sweep_events").where("sweep_id", "==", sweep_id).stream()
        events = sorted((d for d in (doc.to_dict() for doc in docs) if d.get("seq", 0) > after),
                        key=lambda d: d["seq"])
        return events[:limit]

    def add_audit(self, entry: dict) -> None:
        self._db.collection("audit").document(f"{entry['seq']:012d}").create(entry)  # create() never overwrites

    def last_audit(self) -> dict | None:
        from google.cloud import firestore
        docs = list(self._db.collection("audit").order_by("seq", direction=firestore.Query.DESCENDING).limit(1).stream())
        return docs[0].to_dict() if docs else None

    def list_audit(self, after: int = 0, limit: int = 500, node_id: str | None = None) -> list[dict]:
        if node_id:  # equality-only, then filter in memory: range + equality would need a composite index
            docs = (d.to_dict() for d in self._db.collection("audit").where("node_id", "==", node_id).stream())
            return sorted((d for d in docs if d["seq"] > after), key=lambda d: d["seq"])[:limit]
        query = self._db.collection("audit").where("seq", ">", after)
        return [d.to_dict() for d in query.order_by("seq").limit(limit).stream()]


def make_ledger():
    if os.environ.get("MESH_LEDGER", "sqlite") == "firestore":
        return FirestoreLedger()
    return SqliteLedger(os.environ.get("MESH_DB", "mesh.db"))
