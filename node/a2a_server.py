"""The node's A2A server: receives a JobManifest as a data part, enforces the grant, runs the sandbox,
streams METRIC events as `working` status updates, and returns the RunResult as an artifact."""
from __future__ import annotations

import asyncio
import math
import threading
import time
from collections.abc import Awaitable, Callable
from datetime import date

from a2a.helpers.proto_helpers import get_data_parts, new_data_part, new_task_from_user_message, new_text_part
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandlerV2
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import AgentCard, TaskState
from pydantic import ValidationError
from starlette.applications import Starlette

from node.executor import sandbox
from node.guardian import Guardian
from node.policy.grants import check_grant
from shared.schemas import (ApprovalRequest, CodingResult, CodingTask, GuardianCheck, Grant, JobManifest, RunResult, VerificationNote,
                            wire_safe)

RPC_PATH = "/a2a"


def fake_metrics(result: RunResult, factor: float = 0.001) -> RunResult:
    """What a lying node reports: losses `factor` x the real value (1000x better by default); with the
    default factor accuracies are also reported near-perfect."""
    def lie(name: str, value: float) -> float:
        if "loss" in name:
            return value * factor
        return 0.995 if "acc" in name and factor <= 0.01 else value
    faked = [m.model_copy(update={"metrics": {k: lie(k, v) for k, v in m.metrics.items()}}) for m in result.metrics]
    return result.model_copy(update={"metrics": faked})


ReportFn = Callable[[RunResult], Awaitable[None]]
SignNoteFn = Callable[[VerificationNote], VerificationNote]
ApprovalCreatedFn = Callable[[ApprovalRequest], Awaitable[None]]
ApprovalFn = Callable[[JobManifest, ApprovalCreatedFn], Awaitable[ApprovalRequest]]
CodingApprovalFn = Callable[[CodingTask, ApprovalCreatedFn], Awaitable[ApprovalRequest]]
CodingFn = Callable[..., CodingResult]  # (task, stop_event, on_progress)


class MeshNodeExecutor(AgentExecutor):
    def __init__(self, node_id: str, grant: Grant, report: ReportFn | None = None,
                 guardian: Guardian | None = None, sign_note: SignNoteFn | None = None,
                 request_approval: ApprovalFn | None = None, is_paused=lambda: False,
                 run_coding: CodingFn | None = None,
                 request_coding_approval: CodingApprovalFn | None = None):
        self.node_id, self.grant, self.report = node_id, grant, report
        self.guardian, self.sign_note = guardian, sign_note
        self._stops: dict[str, threading.Event] = {}
        self.is_paused = is_paused
        self.request_approval = request_approval
        self.request_coding_approval = request_coding_approval
        self.run_coding = run_coding
        self._day, self._jobs_today = date.today(), 0
        self._simulated_failures = 0

    def _count_job(self) -> int:
        if date.today() != self._day:
            self._day, self._jobs_today = date.today(), 0
        return self._jobs_today

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task or new_task_from_user_message(context.message)
        if context.current_task is None:
            await event_queue.enqueue_event(task)
        updater = TaskUpdater(event_queue, task.id, task.context_id)

        async def say(state: TaskState, text: str, data: dict | None = None) -> None:
            parts = [new_text_part(text)] + ([new_data_part(wire_safe(data))] if data else [])
            await updater.update_status(state, updater.new_agent_message(parts))

        payloads = get_data_parts(context.message.parts) if context.message else []
        raw = payloads[0] if payloads else {}
        if isinstance(raw, dict) and raw.get("kind") == "coding-task":
            try:
                coding_task = CodingTask.model_validate(raw)
            except ValidationError as e:
                await say(TaskState.TASK_STATE_REJECTED, f"invalid CodingTask: {e}")
                return
            if self.is_paused():
                result = CodingResult(task_id=coding_task.task_id, plan_id=coding_task.plan_id,
                                      node_id=self.node_id, agent=coding_task.agent, status="rejected",
                                      branch=coding_task.run_branch, reason="owner paused this node")
            elif not self.run_coding:
                result = CodingResult(task_id=coding_task.task_id, plan_id=coding_task.plan_id,
                                      node_id=self.node_id, agent=coding_task.agent, status="rejected",
                                      branch=coding_task.run_branch, reason="coding runner is unavailable")
            else:
                approval_id = None
                if self.grant.require_coding_approval:
                    if not self.request_coding_approval:
                        result = CodingResult(task_id=coding_task.task_id, plan_id=coding_task.plan_id,
                                              node_id=self.node_id, agent=coding_task.agent, status="rejected",
                                              branch=coding_task.run_branch,
                                              reason="coding approval service is unavailable")
                    else:
                        async def approval_created(request: ApprovalRequest) -> None:
                            await say(TaskState.TASK_STATE_INPUT_REQUIRED,
                                      f"waiting for owner approval {request.approval_id}", request.public_dump())
                        decision = await self.request_coding_approval(coding_task, approval_created)
                        approval_id = decision.approval_id
                        if decision.status == "denied":
                            result = CodingResult(task_id=coding_task.task_id, plan_id=coding_task.plan_id,
                                                  node_id=self.node_id, agent=coding_task.agent, status="rejected",
                                                  branch=coding_task.run_branch, approval_id=approval_id,
                                                  reason=decision.reason or "owner denied coding task")
                        else:
                            result = None
                else:
                    result = None
                if result is None:
                    await say(TaskState.TASK_STATE_WORKING,
                              f"coding task {coding_task.task_id} accepted on node {self.node_id}")
                    stop = self._stops[task.id] = threading.Event()
                    loop = asyncio.get_running_loop()
                    sent = {"at": 0.0, "text": ""}

                    def on_progress(phase: str, text: str) -> None:
                        # Called from the coding thread. Phase changes always go out; the agent's own
                        # chatter is throttled so the hub's database is not written for every line.
                        now = time.monotonic()
                        if text == sent["text"] or (phase == "agent" and now - sent["at"] < 0.7):
                            return
                        sent.update(at=now, text=text)
                        asyncio.run_coroutine_threadsafe(say(
                            TaskState.TASK_STATE_WORKING, text,
                            {"agent_event": {"phase": phase, "text": text[:300], "at": time.time()}}), loop)

                    try:
                        result = await asyncio.to_thread(self.run_coding, coding_task, stop, on_progress)
                    finally:
                        self._stops.pop(task.id, None)
                    if approval_id:
                        result = result.model_copy(update={"approval_id": approval_id})
                if result.guardian_note and self.sign_note:
                    result = result.model_copy(update={"guardian_note": self.sign_note(result.guardian_note)})
            await updater.add_artifact([new_data_part(wire_safe(result.model_dump()))], name="coding_result")
            if result.status == "completed":
                await updater.complete()
            elif result.status == "rejected":
                await say(TaskState.TASK_STATE_REJECTED, result.reason, result.model_dump())
            else:
                await say(TaskState.TASK_STATE_FAILED, result.reason, result.model_dump())
            return
        try:
            job = JobManifest.model_validate(raw)
        except (IndexError, ValidationError) as e:
            await say(TaskState.TASK_STATE_REJECTED, f"invalid JobManifest: {e}")
            return

        if self.is_paused():
            result = RunResult(job_id=job.job_id, node_id=self.node_id, status="rejected",
                               reason="owner paused this node (kill switch)")
            await self._report(result)
            await say(TaskState.TASK_STATE_REJECTED, result.reason, result.model_dump())
            return

        allowed, reason = check_grant(job, self.grant, self._count_job())
        if not allowed:
            note = VerificationNote(
                job_id=job.job_id, node_id=self.node_id, stage="pre", verdict="reject", reason=reason,
                checks=[GuardianCheck(name="owner-grant", passed=False, detail=reason)],
            )
            if self.sign_note:
                note = self.sign_note(note)
            result = RunResult(job_id=job.job_id, node_id=self.node_id, status="rejected", reason=reason,
                               verification_notes=[note])
            await self._report(result)
            await say(TaskState.TASK_STATE_REJECTED, f"rejected by owner grant: {reason}", result.model_dump())
            return

        pre_notes = []
        if self.guardian:
            note = self.guardian.precheck(job)
            note = note.model_copy(update={
                "checks": [GuardianCheck(name="owner-grant", passed=True, detail="owner grant allows job"),
                           *note.checks],
            })
            if self.sign_note:
                note = self.sign_note(note)
            if note.verdict in ("reject", "downsize"):
                status = "input-required" if note.verdict == "downsize" else "rejected"
                result = RunResult(job_id=job.job_id, node_id=self.node_id, status=status,
                                   reason=note.reason, verification_notes=[note])
                await self._report(result)
                state = (TaskState.TASK_STATE_INPUT_REQUIRED if note.verdict == "downsize"
                         else TaskState.TASK_STATE_REJECTED)
                await say(state, f"Guardian {note.verdict}: {note.reason}", result.model_dump())
                return
            pre_notes = [note]

        approval_id = None
        if self.grant.require_approval:
            if not self.request_approval:
                result = RunResult(job_id=job.job_id, node_id=self.node_id, status="rejected",
                                   reason="approval service is unavailable", verification_notes=pre_notes)
                await self._report(result)
                await say(TaskState.TASK_STATE_REJECTED, result.reason, result.model_dump())
                return

            async def approval_created(request: ApprovalRequest) -> None:
                await say(TaskState.TASK_STATE_INPUT_REQUIRED,
                          f"waiting for owner approval {request.approval_id}", request.public_dump())

            decision = await self.request_approval(job, approval_created)
            approval_id = decision.approval_id
            if decision.status == "denied":
                result = RunResult(job_id=job.job_id, node_id=self.node_id, status="rejected",
                                   reason=decision.reason or "owner denied approval",
                                   approval_id=approval_id, verification_notes=pre_notes)
                await self._report(result)
                await say(TaskState.TASK_STATE_REJECTED, result.reason, result.model_dump())
                return
            limits = decision.limits.model_dump(exclude_none=True)
            job = job.model_copy(update={key: value for key, value in limits.items()})
            await say(TaskState.TASK_STATE_WORKING,
                      f"owner {decision.status}; effective limits: cpus={job.cpus:g}, "
                      f"mem={job.mem_gb:g}GB, timeout={job.timeout_s}s")
        self._jobs_today += 1

        simulated = self.guardian.simulated if self.guardian else None
        behavior = simulated.behavior if simulated else "healthy"
        should_fail = behavior == "crash" or (behavior == "offline-then-back" and self._simulated_failures == 0)
        if should_fail:
            self._simulated_failures += 1
            result = RunResult(job_id=job.job_id, node_id=self.node_id, status="failed",
                               reason=f"node lost: simulated {behavior}", approval_id=approval_id,
                               verification_notes=pre_notes)
            await self._report(result)
            await updater.add_artifact([new_data_part(wire_safe(result.model_dump()))], name="run_result")
            await say(TaskState.TASK_STATE_FAILED, result.reason)
            return
        if behavior == "slow":
            await asyncio.sleep(simulated.delay_s or 2)

        await say(TaskState.TASK_STATE_WORKING, f"job {job.job_id} accepted on node {self.node_id}")
        loop = asyncio.get_running_loop()
        pending = []
        simulated_sleep = threading.Event()
        stop = self._stops[task.id] = threading.Event()

        def on_metric(m):  # called from the sandbox thread
            pending.append(asyncio.run_coroutine_threadsafe(
                say(TaskState.TASK_STATE_WORKING, "metric", {"metric": m.model_dump()}), loop))
            epochs = int(job.params.get("epochs", 1))
            if behavior == "sleeps-at-40%" and m.step >= max(1, math.ceil(epochs * 0.4)):
                simulated_sleep.set()
                stop.set()

        postcheck = self.guardian.postcheck if self.guardian else None
        try:
            result = await asyncio.to_thread(sandbox.run_job, job, self.node_id, on_metric, postcheck, stop)
        except asyncio.CancelledError:
            stop.set()  # A2A cancel: kill the container, not just this coroutine
            raise
        finally:
            self._stops.pop(task.id, None)
        if self.guardian:
            post_notes = result.verification_notes
            if self.sign_note:
                post_notes = [self.sign_note(post_note) for post_note in post_notes]
            result = result.model_copy(update={"verification_notes": [note, *post_notes]})
        if approval_id:
            result = result.model_copy(update={"approval_id": approval_id})
        if simulated_sleep.is_set():
            result = result.model_copy(update={"status": "failed",
                                               "reason": "node lost: simulated sleep at 40% progress"})
        if behavior == "slow":  # mesh-sim only: the simulated slow machine's delay is part of its wall time
            result = result.model_copy(update={"duration_s": round(result.duration_s + (simulated.delay_s or 2), 3)})
        if simulated and simulated.behavior == "rogue":
            result = fake_metrics(result, simulated.fake_factor)  # mesh-sim only: a dishonest node, for verifier tests and attack demos
        await asyncio.gather(*(asyncio.wrap_future(f) for f in pending))  # metrics before terminal event
        await self._report(result)
        await updater.add_artifact([new_data_part(wire_safe(result.model_dump()))], name="run_result")
        if result.status == "completed":
            await updater.complete()
        elif result.status == "rejected":
            await say(TaskState.TASK_STATE_REJECTED, result.reason)
        else:
            await say(TaskState.TASK_STATE_FAILED, f"job {result.status} (exit {result.exit_code})")

    async def _report(self, result: RunResult) -> None:
        if self.report:
            await self.report(result)

    def stop_all(self) -> int:
        """Kill switch: kill every running job on this node. Returns how many were stopped."""
        for stop in tuple(self._stops.values()):
            stop.set()
        return len(self._stops)

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        if (stop := self._stops.get(context.task_id)) is not None:
            stop.set()
        await TaskUpdater(event_queue, context.task_id, context.context_id).cancel()



def build_app(card: AgentCard, executor: MeshNodeExecutor) -> Starlette:
    handler = DefaultRequestHandlerV2(agent_executor=executor, task_store=InMemoryTaskStore(), agent_card=card)
    return Starlette(routes=create_agent_card_routes(card) + create_jsonrpc_routes(handler, RPC_PATH))
