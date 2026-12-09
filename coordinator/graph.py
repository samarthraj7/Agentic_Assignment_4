"""LangGraph coordinator: plan -> human approval -> run sweep -> report, with durable checkpoints.

    plan ──► approve ──(approved)──► run ──► report ──► END
      ▲         │
      └─(rejected with feedback: re-plan)   (rejected, no feedback) ──► END

`approve` calls LangGraph `interrupt()`: the graph stops, its state is saved in the SQLite checkpointer, and
it resumes only when a human answers with `Command(resume={"approved": ..., "feedback": ..., "configs": ...})`.
Because state lives in the checkpointer (not in memory), an approval can arrive after the coordinator process
restarts. The run step reuses run_sweep (hardware-aware dispatch, self-correction, cross-node verification).
"""
from __future__ import annotations

import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, TypedDict

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from coordinator.llm import LLM
from coordinator.planner import SweepPlan, make_plan, validate_plan, job_interface
from shared.schemas import JobManifest
from shared.schemas import CodingPlan
from coordinator.coding_planner import make_coding_plan, validate_coding_plan

Runner = Callable[[JobManifest, SweepPlan], Awaitable[dict]]


class MeshState(TypedDict, total=False):
    goal: str
    job: dict
    nodes_summary: str
    warm_start: dict
    plan: dict
    plan_problems: list[str]
    feedback: str
    revisions: int
    approval: dict
    outcome: dict
    report: str
    status: str  # planned | approved | rejected | completed


def default_db() -> str:
    path = Path(os.environ.get("MESH_GRAPH_DB", Path.home() / ".experimentmesh" / "coordinator.db"))
    path.parent.mkdir(parents=True, exist_ok=True)
    return str(path)


def summarize(outcome: dict, plan: dict) -> str:
    runs = {r["job_id"]: r for r in outcome.get("runs", [])}
    best = outcome.get("best_job_id")
    lines = [f"Sweep {outcome.get('sweep_id')} finished: {outcome.get('status')} "
             f"(objective {plan.get('objective')}, plan source: {plan.get('source')})."]
    if best and best in runs:
        assignment = next((a for a in outcome.get("assignments", []) if a["job_id"] == best), {})
        lines.append(f"Best verified result: {best} on {assignment.get('node_name') or runs[best]['node_id']} "
                     f"with params {assignment.get('params', {})}.")
    else:
        lines.append("No result was reproduced on independent hardware; treat the ranking as unverified.")
    for c in outcome.get("corrections", []):
        lines.append(f"Correction ({c.get('kind')}): {c['original_job_id']} -> {c['retry_job_id']}: {c['reason']}")
    for v in outcome.get("verifications", []):
        lines.append(f"Cross-node {v['verdict']}: {v['job_id']}: {v['reason']}")
    return "\n".join(lines)


def build_graph(llm: LLM | None, runner: Runner, checkpointer, max_revisions: int = 2):
    async def plan_node(state: MeshState) -> MeshState:
        job = JobManifest.model_validate(state["job"])
        plan, problems = make_plan(state["goal"], job, llm, state.get("nodes_summary", "unknown"),
                                   feedback=state.get("feedback", ""), warm_start=state.get("warm_start"))
        return {"plan": plan.model_dump(), "plan_problems": problems, "status": "planned"}

    async def approve_node(state: MeshState) -> MeshState:
        answer: dict[str, Any] = interrupt({"question": "Approve this sweep plan?", "plan": state["plan"],
                                            "plan_problems": state.get("plan_problems", [])})
        if not answer.get("approved"):
            return {"approval": answer, "status": "rejected", "feedback": str(answer.get("feedback", ""))[:1000],
                    "revisions": state.get("revisions", 0) + 1}
        plan = dict(state["plan"])
        if answer.get("configs"):  # the human edited the grid: re-validate it like any LLM output
            edited = SweepPlan.model_validate({**plan, "configs": answer["configs"], "source": "human-edited"})
            params, metrics = job_interface(JobManifest.model_validate(state["job"]))
            if errors := validate_plan(edited, params, metrics):
                return {"approval": answer, "status": "rejected", "feedback": "; ".join(errors),
                        "revisions": state.get("revisions", 0) + 1}
            plan = edited.model_dump()
        return {"approval": answer, "plan": plan, "status": "approved", "feedback": ""}

    def after_approval(state: MeshState) -> str:
        if state["status"] == "approved":
            return "run"
        if state.get("feedback") and state.get("revisions", 0) <= max_revisions:
            return "plan"  # human feedback -> the Planner revises
        return END

    async def run_node(state: MeshState) -> MeshState:
        outcome = await runner(JobManifest.model_validate(state["job"]), SweepPlan.model_validate(state["plan"]))
        return {"outcome": outcome}

    async def report_node(state: MeshState) -> MeshState:
        return {"report": summarize(state["outcome"], state["plan"]), "status": "completed"}

    g = StateGraph(MeshState)
    g.add_node("plan", plan_node)
    g.add_node("approve", approve_node)
    g.add_node("run", run_node)
    g.add_node("report", report_node)
    g.add_edge(START, "plan")
    g.add_edge("plan", "approve")
    g.add_conditional_edges("approve", after_approval, {"run": "run", "plan": "plan", END: END})
    g.add_edge("run", "report")
    g.add_edge("report", END)
    return g.compile(checkpointer=checkpointer)


def sweep_runner(hub: str, verify_top_k: int = 1) -> Runner:
    async def run(job: JobManifest, plan: SweepPlan) -> dict:
        from coordinator.sweep import run_sweep
        from coordinator.verify import Objective
        outcome = await run_sweep(job, plan.configs, plan.task_profile, hub, objective=Objective.parse(plan.objective),
                                  verify_top_k=verify_top_k, max_rounds=plan.max_rounds,
                                  search_keys=plan.search_keys or None,
                                  job_seconds_budget=plan.job_seconds_budget)
        return outcome.model_dump()
    return run


async def start_or_resume(thread_id: str, llm: LLM | None, runner: Runner, db: str | None = None,
                          inputs: MeshState | None = None, resume: dict | None = None,
                          checkpointer=None) -> MeshState:
    """One step of the workflow: start a thread (inputs) or answer its pending approval (resume)."""
    async def invoke(saver):
        graph = build_graph(llm, runner, saver)
        config = {"configurable": {"thread_id": thread_id}}
        payload = Command(resume=resume) if resume is not None else inputs
        return await graph.ainvoke(payload, config)

    if checkpointer is not None:
        return await invoke(checkpointer)
    if os.environ.get("MESH_GRAPH_CHECKPOINTER") == "firestore":
        from coordinator.firestore_checkpoint import FirestoreSaver
        return await invoke(FirestoreSaver())
    async with AsyncSqliteSaver.from_conn_string(db or default_db()) as saver:
        return await invoke(saver)


class CodingState(TypedDict, total=False):
    goal: str
    repo: str
    base_branch: str
    repo_tree: list[str]
    readme: str
    empty_repo: bool
    plan: dict
    plan_problems: list[str]
    approval: dict
    outcome: dict
    report: str
    status: str


CodingRunner = Callable[[CodingPlan], Awaitable[dict]]


def build_coding_graph(llm: LLM | None, runner: CodingRunner, checkpointer):
    async def plan_node(state: CodingState) -> CodingState:
        plan, problems = make_coding_plan(
            state["goal"], state["repo"], state.get("base_branch", "main"),
            state.get("repo_tree", []), state.get("readme", ""), state.get("empty_repo", False), llm)
        return {"plan": plan.model_dump(), "plan_problems": problems, "status": "planned"}

    async def approve_node(state: CodingState) -> CodingState:
        answer = interrupt({"question": "Approve this ordered coding task chain?", "plan": state["plan"],
                            "plan_problems": state.get("plan_problems", [])})
        if not answer.get("approved"):
            return {"approval": answer, "status": "rejected"}
        plan = CodingPlan.model_validate({**state["plan"], **({"tasks": answer["tasks"],
                                                               "source": "human-edited"}
                                                              if answer.get("tasks") else {})})
        if errors := validate_coding_plan(plan, state["repo"], state.get("empty_repo", False)):
            raise ValueError("human-edited coding plan is invalid: " + "; ".join(errors))
        return {"approval": answer, "plan": plan.model_dump(), "status": "approved"}

    async def run_node(state: CodingState) -> CodingState:
        return {"outcome": await runner(CodingPlan.model_validate(state["plan"]))}

    async def report_node(state: CodingState) -> CodingState:
        outcome = state["outcome"]
        completed = sum(item.get("status") == "completed" for item in outcome.get("tasks", []))
        return {"status": outcome.get("status", "failed"),
                "report": (f"Coding chain {outcome.get('plan_id')} finished: {outcome.get('status')}. "
                           f"{completed} task result(s) completed on branch {outcome.get('branch')}.")}

    graph = StateGraph(CodingState)
    graph.add_node("plan", plan_node)
    graph.add_node("approve", approve_node)
    graph.add_node("run", run_node)
    graph.add_node("report", report_node)
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "approve")
    graph.add_conditional_edges("approve", lambda state: "run" if state["status"] == "approved" else END,
                                {"run": "run", END: END})
    graph.add_edge("run", "report")
    graph.add_edge("report", END)
    return graph.compile(checkpointer=checkpointer)


async def start_or_resume_coding(thread_id: str, llm: LLM | None, runner: CodingRunner,
                                 db: str | None = None, inputs: CodingState | None = None,
                                 resume: dict | None = None, checkpointer=None) -> CodingState:
    async def invoke(saver):
        graph = build_coding_graph(llm, runner, saver)
        config = {"configurable": {"thread_id": f"coding:{thread_id}"}}
        return await graph.ainvoke(Command(resume=resume) if resume is not None else inputs, config)
    if checkpointer is not None:
        return await invoke(checkpointer)
    if os.environ.get("MESH_GRAPH_CHECKPOINTER") == "firestore":
        from coordinator.firestore_checkpoint import FirestoreSaver
        return await invoke(FirestoreSaver())
    async with AsyncSqliteSaver.from_conn_string(db or default_db()) as saver:
        return await invoke(saver)
