"""Firestore-backed LangGraph checkpointer for single-instance Cloud Run deployment.

The checkpoint types are first serialized by LangGraph's own serializer. Firestore only stores those
typed byte pairs plus normalized keys, avoiding pickle and preserving interrupt/pending-write state.
"""
from __future__ import annotations

import threading
import time

from langgraph.checkpoint.memory import InMemorySaver


def _pair(value: tuple[str, bytes]) -> dict:
    return {"type": value[0], "data": value[1]}


def _unpair(value: dict) -> tuple[str, bytes]:
    return value["type"], bytes(value["data"])


class FirestoreSaver(InMemorySaver):
    """Persist each complete thread snapshot in one Firestore document.

    ExperimentMesh caps inline job code at 256 KiB and sweep plans at 12 configurations, keeping the
    demo workflow below Firestore's 1 MiB document limit. One Cloud Run instance is required so writes
    for the same thread are serialized; deploy/cloudrun.sh enforces that constraint.
    """

    def __init__(self, db=None, collection: str = "langgraph_checkpoints"):
        super().__init__()
        if db is None:
            from google.cloud import firestore
            db = firestore.Client()
        self.db, self.collection = db, collection
        self._loaded: set[str] = set()
        self._lock = threading.RLock()

    def _doc(self, thread_id: str):
        return self.db.collection(self.collection).document(thread_id)

    def _ensure(self, thread_id: str) -> None:
        with self._lock:
            if thread_id in self._loaded:
                return
            snap = self._doc(thread_id).get()
            raw = snap.to_dict() if getattr(snap, "exists", False) else None
            if raw:
                for item in raw.get("checkpoints", []):
                    self.storage[thread_id][item["namespace"]][item["checkpoint_id"]] = (
                        _unpair(item["checkpoint"]), _unpair(item["metadata"]), item.get("parent_id"))
                for item in raw.get("writes", []):
                    outer = (thread_id, item["namespace"], item["checkpoint_id"])
                    inner = (item["task_id"], int(item["index"]))
                    self.writes[outer][inner] = (item["stored_task_id"], item["channel"],
                                                 _unpair(item["value"]), item.get("task_path", ""))
                for item in raw.get("blobs", []):
                    key = (thread_id, item["namespace"], item["channel"], item["version"])
                    self.blobs[key] = _unpair(item["value"])
            self._loaded.add(thread_id)

    def _persist(self, thread_id: str) -> None:
        checkpoints = [
            {"namespace": namespace, "checkpoint_id": checkpoint_id, "checkpoint": _pair(checkpoint),
             "metadata": _pair(metadata), "parent_id": parent_id}
            for namespace, by_id in self.storage.get(thread_id, {}).items()
            for checkpoint_id, (checkpoint, metadata, parent_id) in by_id.items()
        ]
        writes = [
            {"namespace": namespace, "checkpoint_id": checkpoint_id, "task_id": task_id, "index": index,
             "stored_task_id": stored[0], "channel": stored[1], "value": _pair(stored[2]),
             "task_path": stored[3]}
            for (saved_thread, namespace, checkpoint_id), by_task in self.writes.items()
            if saved_thread == thread_id
            for (task_id, index), stored in by_task.items()
        ]
        blobs = [
            {"namespace": namespace, "channel": channel, "version": version, "value": _pair(value)}
            for (saved_thread, namespace, channel, version), value in self.blobs.items()
            if saved_thread == thread_id
        ]
        self._doc(thread_id).set({"thread_id": thread_id, "checkpoints": checkpoints,
                                  "writes": writes, "blobs": blobs, "updated_at": time.time()})

    def get_tuple(self, config):
        thread_id = config["configurable"]["thread_id"]
        self._ensure(thread_id)
        return super().get_tuple(config)

    def list(self, config, *, filter=None, before=None, limit=None):
        if config:
            self._ensure(config["configurable"]["thread_id"])
        yield from super().list(config, filter=filter, before=before, limit=limit)

    def put(self, config, checkpoint, metadata, new_versions):
        thread_id = config["configurable"]["thread_id"]
        with self._lock:
            self._ensure(thread_id)
            result = super().put(config, checkpoint, metadata, new_versions)
            self._persist(thread_id)
            return result

    def put_writes(self, config, writes, task_id, task_path=""):
        thread_id = config["configurable"]["thread_id"]
        with self._lock:
            self._ensure(thread_id)
            super().put_writes(config, writes, task_id, task_path)
            self._persist(thread_id)

    def delete_thread(self, thread_id: str) -> None:
        with self._lock:
            super().delete_thread(thread_id)
            self._doc(thread_id).delete()
            self._loaded.discard(thread_id)
