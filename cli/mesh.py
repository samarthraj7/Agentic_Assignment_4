"""mesh CLI: list nodes/runs and submit a job to a node over A2A (through the hub relay).

  python -m cli.mesh nodes
  python -m cli.mesh submit jobs/smoke --params '{"lr": 0.3}' [--node NODE_ID] [--image python:3.12-slim]
  python -m cli.mesh sweep jobs/smoke --configs '[{"lr":0.1},{"lr":0.2}]'
  python -m cli.mesh runs
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import secrets
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx
from a2a.client import ClientConfig, create_client
from a2a.helpers.proto_helpers import get_data_parts, new_data_part
from a2a.types import CancelTaskRequest, Message, Role, SendMessageRequest, TaskState

from shared.card_trust import card_verifier
from shared.schemas import CodingResult, CodingTask, JobManifest, TaskProfile
from shared.signing import load_or_create_key, node_id_for, public_b64, sign

HUB = os.environ.get("HUB_URL", "http://127.0.0.1:8080").rstrip("/")


def hub_headers() -> dict[str, str]:
    """Coordinator credential for hub writes and job submission (MESH_HUB_TOKEN); never forwarded to nodes."""
    token = os.environ.get("MESH_HUB_TOKEN")
    return {"Authorization": f"Bearer {token}"} if token else {}
CODE_SUFFIXES = {".py", ".txt", ".json", ".yaml", ".yml", ".cfg"}
UpdateFn = Callable[[dict], Awaitable[None]]


def manifest_from_dir(job_dir: Path, image: str, params: dict, timeout_s: int, entrypoint: str = "train.py") -> JobManifest:
    metadata_path = job_dir / "job.json"
    metadata = json.loads(metadata_path.read_text()) if metadata_path.is_file() else {}
    files = {str(p.relative_to(job_dir)): p.read_text() for p in sorted(job_dir.rglob("*"))
             if p.is_file() and p != metadata_path and p.suffix in CODE_SUFFIXES and "__pycache__" not in p.parts}
    return JobManifest(image=image, entrypoint=entrypoint, files=files, params=params, timeout_s=timeout_s,
                       **metadata)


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
        try:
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
                        m["metrics"] = {k: float(v) for k, v in m["metrics"].items()}  # "nan"/"inf" arrive as strings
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
        except asyncio.CancelledError:
            if task_id:  # the run was stopped: the node kills the container
                try:
                    await asyncio.shield(client.cancel_task(CancelTaskRequest(id=task_id)))
                except Exception:  # noqa: BLE001 - best effort while stopping
                    pass
            raise
        return result


async def submit_coding(task: CodingTask, node_id: str, hub: str = HUB, on_event=print,
                        on_update: UpdateFn | None = None, on_progress=None) -> CodingResult:
    """`on_progress(event)` receives the node's live updates ({"phase", "text", "at"}). If this coroutine is
    cancelled (the run was stopped), the node is told to cancel the A2A task, which kills the coding agent."""
    """Send a CodingTask through the same signed-card A2A relay used by ML jobs."""
    async with httpx.AsyncClient(timeout=None, headers=hub_headers()) as h:
        nodes = (await h.get(f"{hub}/nodes")).json()
        pub = next((n["public_key"] for n in nodes if n["node_id"] == node_id), None)
        if pub is None:
            raise LookupError(f"node {node_id} is not registered")
        client = await create_client(f"{hub}/nodes/{node_id}", client_config=ClientConfig(httpx_client=h),
                                     signature_verifier=card_verifier(node_id, pub))
        req = SendMessageRequest(message=Message(message_id=uuid.uuid4().hex, role=Role.ROLE_USER,
                                                 parts=[new_data_part(task.model_dump())]))
        result = None
        task_id = ""
        try:
            async for ev in client.send_message(req):
                if ev.HasField("task"):
                    task_id = ev.task.id
                elif ev.HasField("status_update"):
                    task_id = task_id or ev.status_update.task_id
                if ev.HasField("status_update"):
                    status = ev.status_update.status
                    text = " ".join(part.text for part in status.message.parts if part.text) if status.HasField("message") else ""
                    if text:
                        on_event(text)
                    data = get_data_parts(status.message.parts) if status.HasField("message") else []
                    if data and data[0].get("kind") == "coding-result":
                        result = data[0]
                    elif data and "agent_event" in data[0] and on_progress:
                        await on_progress(data[0]["agent_event"])
                elif ev.HasField("artifact_update"):
                    data = get_data_parts(ev.artifact_update.artifact.parts)
                    if data:
                        result = data[0]
                if on_update and result:
                    await on_update({"type": "coding-result", **result})
        except asyncio.CancelledError:
            if task_id:  # stop the agent on the laptop, not just this connection
                try:
                    await asyncio.shield(client.cancel_task(CancelTaskRequest(id=task_id)))
                except Exception:  # noqa: BLE001 - best effort while stopping
                    pass
            raise
        if not result:
            return CodingResult(task_id=task.task_id, plan_id=task.plan_id, node_id=node_id,
                                agent=task.agent, status="failed", branch=task.run_branch,
                                expected_sha=task.expected_sha, reason="A2A stream ended without a CodingResult")
        return CodingResult.model_validate(result)


def _nodes_summary(nodes: list[dict]) -> str:
    online = [n for n in nodes if n.get("online")]
    parts = [f"{n['name']} ({n['capabilities'].get('accelerator', 'cpu')}, {n['capabilities'].get('cpu_count', '?')} cores"
             + (", owner busy" if (n.get("telemetry") or {}).get("owner_active") else "")
             + (", paused" if (n.get("telemetry") or {}).get("paused") else "") + ")" for n in online]
    return f"{len(online)} online node(s): " + ", ".join(parts) if online else "no nodes online"


async def _plan_command(args) -> None:
    from coordinator.graph import start_or_resume, sweep_runner
    from coordinator.llm import default_llm
    llm, runner = default_llm(), sweep_runner(HUB, args.verify_top_k)
    if llm is None:
        print("GEMINI_API_KEY not set: the Planner will use the deterministic fallback plan.")
    thread = args.thread or uuid.uuid4().hex[:10]
    if args.thread:
        state = await start_or_resume(thread, llm, runner, resume=None, inputs=None)
    else:
        if not args.goal or not args.job_dir:
            raise SystemExit("usage: mesh plan GOAL JOB_DIR  (or --thread ID to resume)")
        job = manifest_from_dir(args.job_dir, args.image, {}, args.timeout)
        async with httpx.AsyncClient() as h:
            summary = _nodes_summary((await h.get(f"{HUB}/nodes")).json())
        state = await start_or_resume(thread, llm, runner, inputs={"goal": args.goal, "job": job.model_dump(),
                                                                    "nodes_summary": summary})
    while "__interrupt__" in state:
        ask = state["__interrupt__"][0].value
        plan = ask["plan"]
        print(f"\nPlan (thread {thread}, source: {plan['source']}): objective {plan['objective']}, "
              f"search {plan['search_keys']}, up to {plan['max_rounds']} round(s)")
        for cfg in plan["configs"]:
            print("  ", cfg)
        print("Rationale:", plan["rationale"])
        for problem in ask.get("plan_problems", []):
            print("  corrected:", problem)
        if args.yes:
            answer = {"approved": True}
        else:
            reply = input("Approve? [y = run / n = cancel / anything else = feedback for the Planner]: ").strip()
            answer = {"approved": True} if reply.lower() in ("y", "yes") else {"approved": False, "feedback":
                                                                               "" if reply.lower() in ("", "n", "no") else reply}
        state = await start_or_resume(thread, llm, runner, resume=answer)
    print(f"\nstatus: {state.get('status')}")
    if state.get("report"):
        print(state["report"])
    if llm and llm.usage:
        print(f"LLM usage: {len(llm.usage)} call(s), {sum(c.prompt_tokens for c in llm.usage)} prompt + "
              f"{sum(c.output_tokens for c in llm.usage)} output tokens "
              f"({llm.usage[-1].provider}/{llm.usage[-1].location}: {llm.model})")


def _agent_command(args) -> None:
    from node.coding.agents import canonical_agent, check_agents, inspect_agent, run_agent
    from node.daemon import load_grant
    home = Path(os.environ.get("MESH_HOME", Path.home() / ".experimentmesh"))
    if args.agent_action == "check":
        agents, (git_ok, git_detail) = check_agents()
        for info in agents:
            state = "signed in" if info.signed_in else "not signed in"
            print(f"{info.name}: {'found' if info.installed else 'missing'}"
                  + (f" · {info.version} · {state}" if info.installed else "")
                  + (f" · {info.detail}" if info.detail else ""))
        print(f"github push: {'ready' if git_ok else 'not ready'} · {git_detail}")
        return
    agent = canonical_agent(args.agent_name)
    grant = load_grant(home, os.environ.get("NODE_NAME", "owner"))
    if args.agent_action == "connect":
        info = inspect_agent(agent)
        agents, (git_ok, git_detail) = check_agents()
        del agents
        if not info.installed:
            raise SystemExit(f"{info.command} is missing; install it first")
        if not info.signed_in:
            fix = "run: claude, then /login" if agent == "claude-code" else "run: codex login"
            raise SystemExit(f"{agent} is not signed in; {fix}")
        if not git_ok:
            raise SystemExit(f"GitHub push is not ready: {git_detail}")
        updated = grant.model_copy(update={
            "coding": True,
            "coding_agents": list(dict.fromkeys([*grant.coding_agents, agent])),
            "allowed_repos": list(dict.fromkeys([*grant.allowed_repos, args.repo])),
        })
        path = home / "grant.json"
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(updated.model_dump_json(indent=2))
        temporary.replace(path)
        print(f"connected {agent} for {args.repo}; the running node will reload this grant")
        return
    if args.agent_action == "disconnect":
        remaining = [item for item in grant.coding_agents if item != agent]
        updated = grant.model_copy(update={"coding_agents": remaining, "coding": bool(remaining)})
        path = home / "grant.json"
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(updated.model_dump_json(indent=2))
        temporary.replace(path)
        print(f"disconnected {agent}")
        return
    info = inspect_agent(agent)
    if not info.installed or not info.signed_in:
        raise SystemExit(f"{agent} is unavailable or signed out")
    result = run_agent(agent, Path.cwd(), "Do not edit files. Reply with exactly: ExperimentMesh agent ready.",
                       timeout_s=120, max_budget_usd=0.25)
    print(result.last_message or result.log[-1000:])
    raise SystemExit(0 if result.exit_code == 0 else 1)


def _join_command(args) -> None:
    """Create a one-time phone pairing and save only the phone's public key locally."""
    import qrcode

    home = Path(os.environ.get("MESH_HOME", Path.home() / ".experimentmesh"))
    key = load_or_create_key(home / "node_key.pem")
    node_id = node_id_for(public_b64(key))
    code = secrets.token_urlsafe(24)
    expires_at = time.time() + args.timeout
    payload = {"node_id": node_id, "code_sha256": hashlib.sha256(code.encode()).hexdigest(),
               "expires_at": expires_at, "ts": time.time()}
    response = httpx.post(f"{HUB}/pairings", json={"node_id": node_id, "payload": payload,
                                                    "signature": sign(key, payload)}, timeout=15)
    if response.status_code == 404:
        raise SystemExit("this node is not registered; start node.daemon, then run mesh join again")
    response.raise_for_status()
    url = f"{HUB}/pair?node_id={node_id}&code={code}"
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.make(fit=True)
    print("Scan this one-time QR code with the owner's phone (expires in 5 minutes):")
    qr.print_ascii(invert=True)
    print(url)
    deadline = time.time() + args.timeout
    while time.time() < deadline:
        status = httpx.get(f"{HUB}/pairings/status", params={"node_id": node_id, "code": code}, timeout=15)
        status.raise_for_status()
        body = status.json()
        if body.get("status") == "completed" and body.get("device"):
            path = home / "paired_device.json"
            temporary = path.with_suffix(".json.tmp")
            temporary.write_text(json.dumps(body["device"], indent=2))
            temporary.chmod(0o600)
            temporary.replace(path)
            print(f"paired owner phone {body['device']['device_id']}; the running node will reload it")
            return
        time.sleep(1)
    raise SystemExit("pairing expired before the phone completed it; run mesh join again")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="mesh")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("nodes")
    sub.add_parser("runs")
    join = sub.add_parser("join", help="pair an owner's phone as this node's approval signer")
    join.add_argument("--timeout", type=int, default=300, choices=range(60, 601), metavar="SECONDS")
    doctor = sub.add_parser("doctor", help="check Docker, hub, clock, grant, GPU and Ollama readiness")
    doctor.add_argument("--json", action="store_true", help="machine-readable check results")
    agent = sub.add_parser("agent", help="check, connect, disconnect or test a local coding agent")
    agent_sub = agent.add_subparsers(dest="agent_action", required=True)
    agent_sub.add_parser("check")
    connect = agent_sub.add_parser("connect")
    connect.add_argument("agent_name", choices=["claude", "claude-code", "codex"])
    connect.add_argument("--repo", required=True, help="allowed GitHub repository as owner/name")
    disconnect = agent_sub.add_parser("disconnect")
    disconnect.add_argument("agent_name", choices=["claude", "claude-code", "codex"])
    test_agent = agent_sub.add_parser("test")
    test_agent.add_argument("agent_name", choices=["claude", "claude-code", "codex"])
    pl = sub.add_parser("plan", help="LLM-planned sweep with human approval (LangGraph)")
    pl.add_argument("goal", nargs="?", default="")
    pl.add_argument("job_dir", type=Path, nargs="?")
    pl.add_argument("--image", default="python:3.12-slim")
    pl.add_argument("--timeout", type=int, default=600)
    pl.add_argument("--verify-top-k", type=int, default=1)
    pl.add_argument("--thread", help="resume an existing planning thread (e.g. after a restart)")
    pl.add_argument("--yes", action="store_true", help="approve the plan without asking")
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
    w.add_argument("--job-seconds-budget", type=int, default=3600,
                   help="maximum reserved container runtime for the whole sweep")
    args = ap.parse_args(argv)

    if args.cmd == "join":
        _join_command(args)
        return

    if args.cmd == "agent":
        _agent_command(args)
        return
    if args.cmd == "plan":
        asyncio.run(_plan_command(args))
        return
    if args.cmd == "doctor":
        from cli.doctor import exit_code, print_report, run_checks
        checks = run_checks(HUB, Path(os.environ.get("MESH_HOME", Path.home() / ".experimentmesh")))
        print_report(checks, args.json)
        raise SystemExit(exit_code(checks))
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
                                        search_keys=args.search_keys.split(",") if args.search_keys else None,
                                        job_seconds_budget=args.job_seconds_budget))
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
