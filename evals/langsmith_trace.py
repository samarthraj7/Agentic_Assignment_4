"""Record LangSmith traces of the real coordinator workflow (plan -> approve -> run -> report).

Needs a LangSmith key in the environment (never in the repo):
    export LANGSMITH_API_KEY=...            # from smith.langchain.com, Settings -> API keys
    LANGSMITH_TRACING=true .venv/bin/python -m evals.langsmith_trace

It starts a throwaway mesh (real hub, two node daemons, Docker), plans a 3-config sweep (Gemini when
GEMINI_API_KEY is set, otherwise the scripted planner used in tests, labelled as such), approves it through the
LangGraph interrupt, runs it, and writes the trace ids and links to evals/results/langsmith_traces.json.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from cli.mesh import manifest_from_dir
from coordinator.graph import start_or_resume, sweep_runner
from coordinator.llm import FakeLLM, default_llm
from evals.live import ROOT, LiveMesh

PROJECT = os.environ.setdefault("LANGSMITH_PROJECT", "experimentmesh")
PLAN = {"configs": [{"lr": 0.05}, {"lr": 0.1}, {"lr": 0.2}], "objective": "loss:min", "search_keys": ["lr"],
        "rationale": "log-spaced learning-rate grid"}


async def traced_workflow() -> dict:
    from langchain_core.tracers.context import collect_runs
    llm = default_llm() or FakeLLM([PLAN, PLAN])
    job = manifest_from_dir(ROOT / "jobs/smoke", "python:3.12-slim", {"epochs": 5, "sleep": 0}, 120)
    db = str(Path(tempfile.mkdtemp(prefix="mesh-trace-")) / "graph.db")
    async with LiveMesh({"idle": "idle-cpu", "gpu": "gpu-box"}) as mesh:
        runner = sweep_runner(mesh.hub, verify_top_k=1)
        with collect_runs() as collected:
            planned = await start_or_resume("trace-1", llm, runner, db=db,
                                            inputs={"goal": "find a stable learning rate", "job": job.model_dump()})
            done = await start_or_resume("trace-1", llm, runner, db=db, resume={"approved": True})
    ids = [str(r.id) for r in collected.traced_runs]
    from langchain_core.tracers.langchain import wait_for_all_tracers
    wait_for_all_tracers()  # traces upload in the background; links exist only once the upload finishes
    links = []
    for run_id in ids:
        for _ in range(10):
            try:
                from langsmith import Client
                links.append(Client().read_run(run_id).url)
                break
            except Exception as exc:  # noqa: BLE001 - LangSmith may need a few seconds to index the run
                error = f"unavailable: {type(exc).__name__}"
                await asyncio.sleep(3)
        else:
            links.append(error)
    return {"generated_at": datetime.now(timezone.utc).isoformat(), "project": PROJECT,
            "planner": getattr(llm, "model", "scripted"), "tracing_enabled": os.environ.get("LANGSMITH_TRACING"),
            "awaited_approval": "__interrupt__" in planned, "status": done.get("status"),
            "report": done.get("report"), "trace_ids": ids, "trace_links": links}


def main() -> int:
    if not os.environ.get("LANGSMITH_API_KEY"):
        raise SystemExit("set LANGSMITH_API_KEY first (see the module docstring)")
    os.environ.setdefault("LANGSMITH_TRACING", "true")
    os.environ.setdefault("MESH_TELEMETRY_INTERVAL", "1")
    logging.disable(logging.WARNING)
    result = asyncio.run(traced_workflow())
    out = Path("evals/results/langsmith_traces.json")
    out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: result[k] for k in ("status", "planner", "trace_ids", "trace_links")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
