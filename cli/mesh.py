"""mesh CLI: list nodes/runs and submit a job to a node over A2A (through the hub relay).

  python -m cli.mesh nodes
  python -m cli.mesh submit jobs/smoke --params '{"lr": 0.3}' [--node NODE_ID] [--image python:3.12-slim]
  python -m cli.mesh sweep jobs/smoke --configs '[{"lr":0.1},{"lr":0.2}]'
  python -m cli.mesh runs
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx
from a2a.client import ClientConfig, create_client
from a2a.helpers.proto_helpers import get_data_parts, new_data_part
from a2a.types import CancelTaskRequest, Message, Role, SendMessageRequest, TaskState

from shared.card_trust import card_verifier
from shared.schemas import JobManifest, TaskProfile

HUB = os.environ.get("HUB_URL", "http://127.0.0.1:8080").rstrip("/")


def hub_headers() -> dict[str, str]:
    """Coordinator credential for hub writes and job submission (MESH_HUB_TOKEN); never forwarded to nodes."""
    token = os.environ.get("MESH_HUB_TOKEN")
    return {"Authorization": f"Bearer {token}"} if token else {}
CODE_SUFFIXES = {".py", ".txt", ".json", ".yaml", ".yml", ".cfg"}
UpdateFn = Callable[[dict], Awaitable[None]]


def manifest_from_dir(job_dir: Path, image: str, params: dict, timeout_s: int, entrypoint: str = "train.py") -> JobManifest:
    files = {str(p.relative_to(job_dir)): p.read_text() for p in sorted(job_dir.rglob("*"))
             if p.is_file() and p.suffix in CODE_SUFFIXES and "__pycache__" not in p.parts}
    return JobManifest(image=image, entrypoint=entrypoint, files=files, params=params, timeout_s=timeout_s)


async def pick_node(hub: str, node_id: str | None) -> str:
    async with httpx.AsyncClient() as h:
        nodes = (await h.get(f"{hub}/nodes")).json()
    online = [n["node_id"] for n in nodes if n["online"]]
    if node_id:
        if node_id not in online:
            raise SystemExit(f"node {node_id} is not online")
        return node_id
    if not online:
        raise SystemExit("no online nodes")
    return online[0]


async def submit(job: JobManifest, node_id: str, hub: str = HUB, on_event=print,
                 on_update: UpdateFn | None = None, abort_if=None) -> dict | None:
    """Send the job over A2A; stream status/metrics; return the RunResult artifact (or rejection data).

    `abort_if(step, metrics) -> reason | None` is checked on every streamed metric; a reason cancels the
    A2A task (the node kills the container) and returns a failed result carrying the metrics seen so far.
    """
    async with httpx.AsyncClient(timeout=None, headers=hub_headers()) as h:
        nodes = (await h.get(f"{hub}/nodes")).json()
        pub = next((n["public_key"] for n in nodes if n["node_id"] == node_id), None)
        if pub is None:
            raise LookupError(f"node {node_id} is not registered")
        # Refuses unsigned, tampered, or substituted Agent Cards (SignatureVerificationError).
        client = await create_client(f"{hub}/nodes/{node_id}", client_config=ClientConfig(httpx_client=h),
                                     signature_verifier=card_verifier(node_id, pub))
        req = SendMessageRequest(message=Message(message_id=uuid.uuid4().hex, role=Role.ROLE_USER,
                                                 parts=[new_data_part(job.model_dump())]))
        result = None
        task_id, seen = "", []
        async for ev in client.send_message(req):
            if ev.HasField("task"):
                task_id = ev.task.id
            elif ev.HasField("status_update"):
                task_id = task_id or ev.status_update.task_id
            if ev.HasField("status_update"):
                st = ev.status_update.status
                data = get_data_parts(st.message.parts) if st.HasField("message") else []
                text = " ".join(p.text for p in st.message.parts if p.text) if st.HasField("message") else ""
                if data and "metric" in data[0]:
                    m = data[0]["metric"]
                    on_event(f"  step {int(m['step'])}: " + ", ".join(f"{k}={v:.4g}" for k, v in m["metrics"].items()))
                    if on_update:
                        await on_update({"type": "metric", "job_id": job.job_id,
                                         "node_id": node_id, "metric": m})
                    seen.append({"step": int(m["step"]), "metrics": m["metrics"]})
                    if abort_if and (why := abort_if(int(m["step"]), m["metrics"])):
                        on_event(f"[abort] {why}")
                        if task_id:
                            await client.cancel_task(CancelTaskRequest(id=task_id))
                        aborted = {"job_id": job.job_id, "node_id": node_id, "status": "failed",
                                   "reason": f"aborted by coordinator: {why}", "metrics": seen}
                        if on_update:
                            await on_update({"type": "result", "job_id": job.job_id,
                                             "node_id": node_id, "run": aborted})
                        return aborted
                else:
                    display_state = TaskState.Name(st.state).removeprefix("TASK_STATE_").lower()
                    state = display_state.replace("_", "-")
                    on_event(f"[{display_state}] {text}")
                    if on_update:
                        await on_update({"type": "status", "job_id": job.job_id,
                                         "node_id": node_id, "state": state, "text": text})
                    if data and st.state in (TaskState.TASK_STATE_REJECTED, TaskState.TASK_STATE_INPUT_REQUIRED):
                        result = data[0]
                        if on_update and "status" in result:
                            await on_update({"type": "result", "job_id": job.job_id,
                                             "node_id": node_id, "run": result})
            elif ev.HasField("artifact_update"):
                result = get_data_parts(ev.artifact_update.artifact.parts)[0]
                if on_update:
                    await on_update({"type": "result", "job_id": job.job_id,
                                     "node_id": node_id, "run": result})
        return result


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="mesh")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("nodes")
    sub.add_parser("runs")
    for name in ("pause", "resume"):  # local kill switch: works even if the hub is down or compromised
        sub.add_parser(name, help=f"{name} this machine's node (MESH_HOME)")
    s = sub.add_parser("submit")
    s.add_argument("job_dir", type=Path)
    s.add_argument("--node")
    s.add_argument("--params", default="{}")
    s.add_argument("--image", default="python:3.12-slim")
    s.add_argument("--timeout", type=int, default=600)
    w = sub.add_parser("sweep")
    w.add_argument("job_dir", type=Path)
    w.add_argument("--configs", required=True, help="JSON list of parameter dictionaries")
    w.add_argument("--profile", default="{}", help="JSON TaskProfile scheduling hints")
    w.add_argument("--image", default="python:3.12-slim")
    w.add_argument("--timeout", type=int, default=600)
    w.add_argument("--objective", default="loss:min", help="metric:min|max used to rank and verify results")
    w.add_argument("--verify-top-k", type=int, default=1, help="re-run the best k results on other nodes")
    w.add_argument("--max-rounds", type=int, default=1, help="extra rounds widen the search past a range edge")
    w.add_argument("--search-keys", help="comma-separated params to widen (default: params that vary)")
    w.add_argument("--divergence-factor", type=float, default=5.0, help="abort when loss exceeds this x initial")
    args = ap.parse_args(argv)

    if args.cmd in ("pause", "resume"):
        flag = Path(os.environ.get("MESH_HOME", Path.home() / ".experimentmesh")) / "paused"
        if args.cmd == "pause":
            flag.parent.mkdir(parents=True, exist_ok=True)
            flag.write_text("paused by owner (cli)\n")
            print(f"kill switch ON: node refuses new jobs and kills running ones within ~1s ({flag})")
        else:
            flag.unlink(missing_ok=True)
            print("kill switch OFF: node accepts jobs again (grant and Guardian still apply)")
        return
    if args.cmd in ("nodes", "runs"):
        print(json.dumps(httpx.get(f"{HUB}/{args.cmd}").json(), indent=2))
        return
    if args.cmd == "sweep":
        from coordinator.sweep import run_sweep
        configs = json.loads(args.configs)
        if not isinstance(configs, list) or not all(isinstance(item, dict) for item in configs):
            raise SystemExit("--configs must be a JSON list of objects")
        base = manifest_from_dir(args.job_dir, args.image, {}, args.timeout)
        from coordinator.verify import Objective
        outcome = asyncio.run(run_sweep(base, configs, TaskProfile.model_validate_json(args.profile), HUB,
                                        objective=Objective.parse(args.objective), verify_top_k=args.verify_top_k,
                                        max_rounds=args.max_rounds, divergence_factor=args.divergence_factor,
                                        search_keys=args.search_keys.split(",") if args.search_keys else None))
        print(json.dumps(outcome.model_dump(), indent=2))
        sys.exit(0 if outcome.status == "completed" else 1)

    job = manifest_from_dir(args.job_dir, args.image, json.loads(args.params), args.timeout)
    node_id = asyncio.run(pick_node(HUB, args.node))
    print(f"submitting job {job.job_id} to node {node_id} via {HUB}")
    result = asyncio.run(submit(job, node_id))
    print(json.dumps(result, indent=2))
    sys.exit(0 if result and result.get("status") == "completed" else 1)


if __name__ == "__main__":
    main()
