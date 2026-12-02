"""MCP server so Claude Code (or any MCP client) can use ExperimentMesh as a tool.

    claude mcp add experimentmesh -e HUB_URL=https://<hub> -e MESH_HUB_TOKEN=<key> -- \
        /path/to/repo/.venv/bin/python -m cli.mcp_server

Tools talk to the hub over its HTTP API. Claude can look at computers and experiments and propose a plan,
but it cannot approve one: approval stays with a person in the web app (the tool returns the link). This keeps
the human-approval guardrail even when the requester is another agent.
"""
from __future__ import annotations

import os

import httpx
from mcp.server.mcpserver import MCPServer

server = MCPServer("experimentmesh", instructions=(
    "ExperimentMesh runs ML experiments across teammates' computers. Use create_plan to propose an experiment; "
    "a person must approve it in the web app before anything runs. For coding projects pass the GitHub "
    "repository and every collaborator's GitHub username."))


def _hub() -> str:
    return os.environ.get("HUB_URL", "http://127.0.0.1:8080").rstrip("/")


def _client() -> httpx.Client:
    token = os.environ.get("MESH_HUB_TOKEN")
    return httpx.Client(base_url=_hub(), timeout=60,
                        headers={"authorization": f"Bearer {token}"} if token else {})


def _get(path: str):
    with _client() as c:
        r = c.get(path)
        r.raise_for_status()
        return r.json()


def _current_tasks(sweep: dict, events: list[dict]) -> list[dict]:
    """Latest state per job: which computer runs it, its settings, status and newest metric."""
    jobs: dict[str, dict] = {}
    for a in sweep.get("assignments", []):
        jobs[a["job_id"]] = {"job_id": a["job_id"], "computer": a.get("node_name"), "params": a.get("params"),
                             "status": "assigned" if a.get("node_id") else "unscheduled"}
    for e in events:
        j = jobs.setdefault(e.get("job_id") or "", {"job_id": e.get("job_id")})
        if e["type"] == "assignment":
            j.update(computer=e.get("node_name"), params=e.get("params"), status="assigned")
        elif e["type"] == "status":
            j["status"] = e.get("state")
        elif e["type"] == "metric":
            j.update(status="working", latest=e.get("metric"))
        elif e["type"] == "result":
            j["status"] = (e.get("run") or {}).get("status")
    jobs.pop("", None)
    return list(jobs.values())


@server.tool()
def list_computers() -> list[dict]:
    """Computers connected to the mesh, with live load and whether the owner paused them."""
    out = []
    for n in _get("/nodes"):
        t, c = n.get("telemetry") or {}, n.get("capabilities") or {}
        out.append({"name": n.get("name"), "node_id": n["node_id"], "online": n.get("online"),
                    "accelerator": c.get("accelerator"), "cpu_count": c.get("cpu_count"),
                    "cpu_percent": t.get("cpu_percent"), "ram_free_gb": t.get("ram_free_gb"),
                    "running_jobs": t.get("running_jobs"), "paused": t.get("paused", False)})
    return out


@server.tool()
def list_workloads() -> list[str]:
    """Built-in training jobs that an experiment can optimise (for example fashion_mnist)."""
    return _get("/plan-jobs")


@server.tool()
def create_plan(goal: str, workload: str = "fashion_mnist", project_type: str = "auto",
                github_repo: str = "", github_usernames: list[str] | None = None) -> dict:
    """Propose an experiment. Returns the validated plan and the link where a person approves it.

    project_type: "ml", "coding" or "auto". Coding projects need github_repo (owner/name) and the GitHub
    username of every collaborator; the report is committed to that repo after a person approves it.
    """
    body: dict = {"goal": goal, "job_name": workload, "project_type": project_type}
    if github_repo or github_usernames:
        body["github"] = {"repo": github_repo, "collaborators": github_usernames or []}
    with _client() as c:
        r = c.post("/plans", json=body)
    if r.status_code >= 400:
        return {"error": r.json().get("detail", r.text)}
    plan = r.json()
    return {"thread_id": plan["thread_id"], "status": plan.get("status"), "plan": plan.get("plan"),
            "plan_problems": plan.get("plan_problems"), "github": plan.get("github"),
            "approve_at": f"{_hub()}/#plan={plan['thread_id']}",
            "note": "Nothing runs until a person approves this plan in the web app."}


@server.tool()
def get_plan(thread_id: str) -> dict:
    """Status of a plan: awaiting-approval, running, completed (with its report) or failed."""
    p = _get(f"/plans/{thread_id}")
    return {k: p.get(k) for k in ("thread_id", "goal", "status", "plan", "report", "error", "github")} | {
        "sweep_id": (p.get("outcome") or {}).get("sweep_id")}


@server.tool()
def list_experiments(limit: int = 10) -> list[dict]:
    """Recent experiments (sweeps) with their status."""
    return [{"sweep_id": s["sweep_id"], "status": s.get("status"), "jobs": len(s.get("assignments", []))}
            for s in _get("/sweeps")[:limit]]


@server.tool()
def experiment_status(sweep_id: str) -> dict:
    """What is happening now: every job, the computer it runs on, its settings, status and latest metric."""
    sweep = _get(f"/sweeps/{sweep_id}")
    events = _get(f"/sweeps/{sweep_id}/events")
    return {"sweep_id": sweep_id, "status": sweep.get("status"), "tasks": _current_tasks(sweep, events),
            "corrections": [e for e in events if e["type"] == "correction"],
            "verifications": [e for e in events if e["type"] == "verification"]}


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
