"""Durable web wrapper for Gemini coding plans and approved cross-laptop chains."""
from __future__ import annotations

import asyncio
import os
import time
import uuid

from coordinator.chain import run_chain
from coordinator.graph import start_or_resume_coding
from coordinator.llm import default_llm
from hub.github import read_repo_context


class WebCodingPlanner:
    def __init__(self, ledger, hub: str | None = None, db: str | None = None, llm=None,
                 runner=None, context_reader=read_repo_context):
        self.ledger = ledger
        self.hub = (hub or os.environ.get("HUB_URL", "http://127.0.0.1:8080")).rstrip("/")
        self.db, self.llm, self.runner = db, llm, runner
        self.context_reader = context_reader
        self.tasks: set[asyncio.Task] = set()
        self.running: dict[str, asyncio.Task] = {}

    def use_local_hub(self, port: int) -> None:
        if not os.environ.get("HUB_URL"):
            self.hub = f"http://127.0.0.1:{port}"

    def _llm(self):
        return self.llm if self.llm is not None else default_llm()

    async def create(self, goal: str, github: dict, base_branch: str = "main") -> dict:
        if not goal.strip() or len(goal) > 2000:
            raise ValueError("goal must be between 1 and 2000 characters")
        context = await self.context_reader(github["repo"], base_branch)
        thread_id = uuid.uuid4().hex[:12]
        async def runner(plan):
            if self.runner:
                return await self.runner(thread_id, plan)
            return (await run_chain(thread_id, plan.repo, plan.base_branch, plan.tasks, self.hub,
                                    base_sha=context.get("base_sha"))).model_dump()
        state = await start_or_resume_coding(thread_id, self._llm(), runner, db=self.db, inputs={
            "goal": goal.strip(), "repo": github["repo"], "base_branch": base_branch,
            "repo_tree": context["tree"], "readme": context["readme"], "empty_repo": context["empty"],
        })
        now = time.time()
        record = {"thread_id": thread_id, "kind": "coding", "project_type": "coding",
                  "goal": goal.strip(), "github": github, "base_branch": base_branch,
                  "repo_context": {"tree": context["tree"], "empty": context["empty"],
                                   "base_sha": context.get("base_sha")},
                  "plan": state.get("plan"), "plan_problems": state.get("plan_problems", []),
                  "status": "awaiting-approval" if "__interrupt__" in state else state.get("status", "planned"),
                  "created_at": now, "updated_at": now}
        self.ledger.upsert_plan(thread_id, record)
        return record

    def get(self, thread_id: str):
        record = self.ledger.get_plan(thread_id)
        return record if record and record.get("kind") == "coding" else None

    async def decide(self, thread_id: str, approved: bool, feedback: str = "", tasks=None) -> dict:
        record = self.get(thread_id)
        if not record:
            raise LookupError("unknown coding planning thread")
        if record.get("status") != "awaiting-approval":
            raise RuntimeError("coding plan is not awaiting approval")
        if not approved:
            updated = {**record, "status": "rejected", "updated_at": time.time()}
            self.ledger.upsert_plan(thread_id, updated)
            return updated
        running = {**record, "status": "running", "updated_at": time.time()}
        self.ledger.upsert_plan(thread_id, running)
        task = asyncio.create_task(self._finish(thread_id, {"approved": True, **({"tasks": tasks} if tasks else {})}))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        self.running[thread_id] = task
        task.add_done_callback(lambda _t: self.running.pop(thread_id, None))
        return running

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
        record = self.get(thread_id) or {}
        async def runner(plan):
            if self.runner:
                return await self.runner(thread_id, plan)
            context = record.get("repo_context") or {}
            return (await run_chain(thread_id, plan.repo, plan.base_branch, plan.tasks, self.hub,
                                    base_sha=context.get("base_sha"))).model_dump()
        try:
            state = await start_or_resume_coding(thread_id, self._llm(), runner, db=self.db, resume=answer)
            updated = {**record, "status": state.get("status", "failed"), "outcome": state.get("outcome"),
                       "report": state.get("report", ""), "updated_at": time.time()}
        except Exception as exc:
            updated = {**record, "status": "failed", "error": str(exc)[:1000], "updated_at": time.time()}
        self.ledger.upsert_plan(thread_id, updated)
