"""Durable web-facing wrapper around the LangGraph planner workflow.

The UI never sends source code or filesystem paths.  It selects a server-owned job from a small
catalog, submits a natural-language goal, and receives the same validated/interruptible plan used by
``mesh plan``.  Approved sweeps run in a background task while the browser polls the durable ledger.
"""
from __future__ import annotations

import asyncio
import os
import time
import uuid
from pathlib import Path
from typing import Any

from cli.mesh import manifest_from_dir
from coordinator.graph import Runner, start_or_resume, sweep_runner
from coordinator.llm import LLM, default_llm

JOB_IMAGES = {
    "fashion_mnist": "experimentmesh/torch-cpu:0.1",
    "smoke": "python:3.12-slim",
}


class WebPlanner:
    def __init__(self, ledger, hub: str | None = None, job_root: Path | None = None,
                 db: str | None = None, llm: LLM | None = None, runner: Runner | None = None):
        self.ledger = ledger
        self.hub_configured = bool(hub or os.environ.get("HUB_URL")) or runner is not None
        self.hub = (hub or os.environ.get("HUB_URL", "http://127.0.0.1:8080")).rstrip("/")
        self.job_root = job_root or Path(os.environ.get("MESH_JOB_ROOT", Path(__file__).parents[1] / "jobs"))
        self.db = db
        self.llm = llm
        self.runner = runner or sweep_runner(self.hub)
        self.tasks: set[asyncio.Task] = set()
        self.running: dict[str, asyncio.Task] = {}

    def jobs(self) -> list[str]:
        if not self.job_root.exists():
            return []
        return sorted(path.name for path in self.job_root.iterdir()
                      if path.name in JOB_IMAGES and path.is_dir() and (path / "train.py").is_file())

    def use_local_hub(self, port: int) -> None:
        """Without HUB_URL, approved sweeps call this hub over loopback on the port it is actually serving."""
        if not self.hub_configured:
            self.hub = f"http://127.0.0.1:{port}"
            self.runner = sweep_runner(self.hub)
            self.hub_configured = True

    def planner_mode(self) -> str:
        """"gemini" when plans come from the LLM and feedback can revise them; "fallback" otherwise."""
        return "gemini" if self.llm is not None or os.environ.get("GEMINI_API_KEY") else "fallback"

    def _current_llm(self) -> LLM | None:
        """Create a configured cloud client per request, or reuse an injected test/local client."""
        return self.llm if self.llm is not None else default_llm()

    def _job(self, name: str, image: str, timeout_s: int):
        if name not in self.jobs():
            raise ValueError(f"unknown job {name!r}; choose one of {self.jobs()}")
        return manifest_from_dir(self.job_root / name, image, {}, timeout_s)

    def _warm_start(self, job_name: str) -> dict | None:
        """Use only independently verified winners, preventing an untrusted result from poisoning memory."""
        for record in self.ledger.list_plans(100):
            if record.get("job_name") != job_name or record.get("status") != "completed":
                continue
            outcome = record.get("outcome") or {}
            best = outcome.get("best_job_id")
            assignment = next((item for item in outcome.get("assignments", [])
                               if item.get("job_id") == best), None)
            if assignment and isinstance(assignment.get("params"), dict):
                return assignment["params"]
        return None

    @staticmethod
    def _view(thread_id: str, record: dict, state: dict | None = None) -> dict:
        result = {**record, "thread_id": thread_id}
        if state is not None:
            result["status"] = state.get("status", result.get("status", "planned"))
            result["plan"] = state.get("plan")
            result["plan_problems"] = state.get("plan_problems", [])
            result["report"] = state.get("report", "")
            result["outcome"] = state.get("outcome")
            if "__interrupt__" in state:
                prompt = state["__interrupt__"][0].value
                result.update({"status": "awaiting-approval", "plan": prompt.get("plan"),
                               "plan_problems": prompt.get("plan_problems", [])})
        return result

    async def create(self, goal: str, job_name: str, image: str | None = None,
                     timeout_s: int = 600, github: dict | None = None) -> dict:
        if not goal.strip() or len(goal) > 2000:
            raise ValueError("goal must be between 1 and 2000 characters")
        if timeout_s < 1 or timeout_s > 3600:
            raise ValueError("timeout_s must be between 1 and 3600")
        selected_image = image or JOB_IMAGES.get(job_name, "python:3.12-slim")
        job = self._job(job_name, selected_image, timeout_s)
        thread_id = uuid.uuid4().hex[:12]
        nodes = self.ledger.list_nodes()
        online = [n for n in nodes if n.get("telemetry")]
        nodes_summary = (f"{len(online)} registered node(s): " + ", ".join(
            f"{n.get('name', n['node_id'])} ({n.get('capabilities', {}).get('accelerator', 'cpu')}, "
            f"{n.get('capabilities', {}).get('cpu_count', '?')} cores)" for n in online))
        llm = self._current_llm()
        warm_start = self._warm_start(job_name)
        state = await start_or_resume(thread_id, llm, self.runner, db=self.db,
                                      inputs={"goal": goal.strip(), "job": job.model_dump(),
                                              "nodes_summary": nodes_summary, "warm_start": warm_start})
        now = time.time()
        record = self._view(thread_id, {"goal": goal.strip(), "job_name": job_name, "image": selected_image,
                                        "warm_start": warm_start, "created_at": now, "updated_at": now,
                                        "project_type": "coding" if github else "ml", "github": github}, state)
        if llm and llm.usage:
            record["llm"] = {"model": llm.model, "calls": len(llm.usage),
                             "provider": llm.usage[-1].provider, "location": llm.usage[-1].location,
                             "prompt_tokens": sum(call.prompt_tokens for call in llm.usage),
                             "output_tokens": sum(call.output_tokens for call in llm.usage)}
        self.ledger.upsert_plan(thread_id, record)
        return record

    def get(self, thread_id: str) -> dict | None:
        return self.ledger.get_plan(thread_id)

    def list(self, limit: int = 25) -> list[dict]:
        return self.ledger.list_plans(limit)

    async def decide(self, thread_id: str, approved: bool, feedback: str = "",
                     configs: list[dict[str, Any]] | None = None) -> dict:
        record = self.ledger.get_plan(thread_id)
        if not record:
            raise LookupError("unknown planning thread")
        if record.get("status") != "awaiting-approval":
            raise RuntimeError("plan is not awaiting approval")
        if not approved and feedback.strip() and configs is None and self.planner_mode() == "fallback":
            raise RuntimeError("Gemini is not configured on this hub, so feedback cannot change the plan. "
                               "Approve it, start a new experiment, or set GEMINI_API_KEY on the hub.")
        answer: dict[str, Any] = {"approved": approved, "feedback": feedback[:1000]}
        if configs is not None:
            answer["configs"] = configs
        if approved:
            running = {**record, "status": "running", "updated_at": time.time()}
            self.ledger.upsert_plan(thread_id, running)
            task = asyncio.create_task(self._finish(thread_id, answer))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)
            self.running[thread_id] = task
            task.add_done_callback(lambda _t: self.running.pop(thread_id, None))
            return running
        state = await start_or_resume(thread_id, self._current_llm(), self.runner, db=self.db, resume=answer)
        updated = self._view(thread_id, {**record, "updated_at": time.time()}, state)
        self.ledger.upsert_plan(thread_id, updated)
        return updated

    async def stop(self, thread_id: str) -> dict:
        """Stop a running (or still-to-approve) plan from the website: cancel its background task, which cancels
        the A2A task on the laptop and kills the job or coding agent, then record it as cancelled."""
        record = self.ledger.get_plan(thread_id)
        if not record:
            raise LookupError("unknown planning thread")
        if record.get("status") not in ("running", "awaiting-approval", "planned"):
            raise RuntimeError(f"plan is already {record.get('status')}")
        task = self.running.pop(thread_id, None)
        if task and not task.done():
            task.cancel()
            await asyncio.wait([task], timeout=15)
        updated = {**record, "status": "cancelled", "error": "stopped from the website", "updated_at": time.time()}
        self.ledger.upsert_plan(thread_id, updated)
        return updated

    async def _finish(self, thread_id: str, answer: dict) -> None:
        record = self.ledger.get_plan(thread_id) or {"thread_id": thread_id}
        try:
            state = await start_or_resume(thread_id, self._current_llm(), self.runner, db=self.db, resume=answer)
            updated = self._view(thread_id, {**record, "updated_at": time.time()}, state)
        except Exception as exc:  # persisted for the Reports UI; never leave a plan stuck on "running"
            updated = {**record, "status": "failed", "error": str(exc)[:1000], "updated_at": time.time()}
        self.ledger.upsert_plan(thread_id, updated)
