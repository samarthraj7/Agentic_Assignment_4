"""Ordered coding-task handoff across owner-approved laptops."""
from __future__ import annotations

import time
import re
from collections.abc import Awaitable, Callable

import httpx

from shared.schemas import CodingChainResult, CodingResult, CodingTask, CodingTaskSpec

Dispatch = Callable[[CodingTask, str], Awaitable[CodingResult]]
Event = Callable[[dict], Awaitable[None]]


def eligible_nodes(nodes: list[dict], repo: str) -> list[dict]:
    eligible = []
    for node in nodes:
        grant = node.get("grant") or {}
        agents = (node.get("telemetry") or {}).get("coding_agents") or grant.get("coding_agents") or []
        if (node.get("online") and grant.get("coding") and repo in grant.get("allowed_repos", [])
                and agents and not (node.get("telemetry") or {}).get("paused")):
            eligible.append({**node, "_coding_agents": agents})
    return eligible


async def _nodes(hub: str) -> list[dict]:
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.get(f"{hub.rstrip('/')}/nodes")
        response.raise_for_status()
        return response.json()


class ChainReporter:
    def __init__(self, hub: str, plan_id: str):
        from cli.mesh import hub_headers
        self.base, self.plan_id = hub.rstrip("/"), plan_id
        self.client = httpx.AsyncClient(timeout=5, headers=hub_headers())

    async def save(self, payload: dict) -> None:
        try:
            response = await self.client.post(f"{self.base}/coding-runs/{self.plan_id}", json=payload)
            response.raise_for_status()
        except httpx.HTTPError:
            pass

    async def event(self, payload: dict) -> None:
        try:
            response = await self.client.post(f"{self.base}/coding-runs/{self.plan_id}/events", json=payload)
            response.raise_for_status()
        except httpx.HTTPError:
            pass

    async def close(self) -> None:
        await self.client.aclose()


async def run_chain(plan_id: str, repo: str, base_branch: str, specs: list[CodingTaskSpec], hub: str,
                    dispatch: Dispatch | None = None, get_nodes=None, event: Event | None = None,
                    reporter: ChainReporter | None = None,
                    base_sha: str | None = None) -> CodingChainResult:
    if not 1 <= len(specs) <= 8:
        raise ValueError("coding chain requires 1 to 8 tasks")
    if base_sha is not None and not re.fullmatch(r"[0-9a-f]{40}", base_sha):
        raise ValueError("base_sha must be a full Git commit SHA")
    from cli.mesh import submit_coding
    dispatch = dispatch or (lambda task, node_id: submit_coding(task, node_id, hub))
    get_nodes = get_nodes or (lambda: _nodes(hub))
    reporter = reporter or ChainReporter(hub, plan_id)

    async def emit(payload: dict) -> None:
        await reporter.event(payload)
        if event:
            await event(payload)

    run_branch = f"mesh/{plan_id}"
    results: list[CodingResult] = []
    # An existing repository starts task 0 from the exact approved base commit on the run branch.
    # Only a repository with no base commit may let task 0 create `main`.
    expected_sha = base_sha
    last_node = None
    await reporter.save({"plan_id": plan_id, "kind": "coding", "repo": repo, "branch": run_branch,
                         "base_sha": base_sha, "status": "running", "tasks": [], "created_at": time.time()})
    for index, spec in enumerate(specs):
        nodes = eligible_nodes(await get_nodes(), repo)
        ordered = [node for node in nodes if node["node_id"] != last_node] + [
            node for node in nodes if node["node_id"] == last_node]
        if spec.node_name:
            ordered.sort(key=lambda node: node.get("name") != spec.node_name)
        if not ordered:
            outcome = CodingChainResult(plan_id=plan_id, repo=repo, branch=run_branch, status="needs-human",
                                        tasks=results, reason="no eligible coding laptop is online")
            await reporter.save(outcome.model_dump())
            await reporter.close()
            return outcome
        completed = None
        failures = []
        for node in ordered[:2]:
            agent = spec.agent if spec.agent in node["_coding_agents"] else node["_coding_agents"][0]
            task = CodingTask(
                task_id=f"{plan_id}-{index:02d}", plan_id=plan_id, repo=repo, title=spec.title,
                instructions=spec.instructions, acceptance_command=spec.acceptance_command,
                allowed_files=spec.allowed_files, agent=agent, task_index=index, total_tasks=len(specs),
                base_branch=base_branch, run_branch=run_branch, expected_sha=expected_sha,
                setup_task=index == 0 and expected_sha is None,
            )
            await emit({"type": "coding-assignment", "task_id": task.task_id, "title": task.title,
                        "node_id": node["node_id"], "node_name": node.get("name"), "agent": agent,
                        "expected_sha": expected_sha})
            result = await dispatch(task, node["node_id"])
            results.append(result)
            await emit({"type": "coding-result", **result.model_dump()})
            if result.status == "completed":
                completed = result
                break
            failures.append(f"{node.get('name')}: {result.reason}")
            await emit({"type": "coding-reassign", "task_id": task.task_id,
                        "reason": result.reason, "from_node": node["node_id"]})
        if not completed:
            outcome = CodingChainResult(plan_id=plan_id, repo=repo, branch=run_branch, status="needs-human",
                                        tasks=results, reason="; ".join(failures) or "task failed")
            await reporter.save(outcome.model_dump())
            await reporter.close()
            return outcome
        expected_sha, last_node = completed.commit_sha, completed.node_id

    candidates = [node for node in eligible_nodes(await get_nodes(), repo) if node["node_id"] != last_node]
    if not candidates:
        outcome = CodingChainResult(plan_id=plan_id, repo=repo, branch=run_branch, status="needs-human",
                                    tasks=results, reason="no different laptop is available for the final check")
        await reporter.save(outcome.model_dump())
        await reporter.close()
        return outcome
    verifier = candidates[0]
    last_spec = specs[-1]
    agent = verifier["_coding_agents"][0]
    check = CodingTask(
        task_id=f"{plan_id}-verify", plan_id=plan_id, repo=repo, title="independent final check",
        instructions="Check out the exact final commit and run the complete acceptance suite.",
        acceptance_command=last_spec.acceptance_command, agent=agent, task_index=len(specs) - 1,
        total_tasks=len(specs), base_branch=base_branch, run_branch=run_branch, expected_sha=expected_sha,
        verification_only=True,
    )
    await emit({"type": "coding-verification", "task_id": check.task_id, "node_id": verifier["node_id"],
                "node_name": verifier.get("name"), "expected_sha": expected_sha})
    final = await dispatch(check, verifier["node_id"])
    await emit({"type": "coding-result", **final.model_dump()})
    status = "completed" if final.status == "completed" and final.test_passed else "failed"
    outcome = CodingChainResult(plan_id=plan_id, repo=repo, branch=run_branch, status=status,
                                tasks=results, final_check=final,
                                reason="" if status == "completed" else final.reason)
    await reporter.save({**outcome.model_dump(), "completed_at": time.time()})
    await reporter.close()
    return outcome
