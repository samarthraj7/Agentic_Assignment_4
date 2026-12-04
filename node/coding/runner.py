"""Execute one approved coding task in a node-owned workspace."""
from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path

from node.coding.agents import AgentRun, run_agent
from node.coding.workspace import WorkspaceError, WorkspaceManager
from node.guardian.code_check import check_coding_diff
from shared.schemas import CodingResult, CodingTask, Grant

MAX_TEST_OUTPUT = 32_000


def _local_command(command: list[str]) -> list[str]:
    """`python`/`pytest` on PATH may be a system Python without pytest (Homebrew's, on a Mac); use this node's own
    interpreter, which ships with pytest.
    ponytail: Python projects with their own dependencies need a per-project venv; add it when a demo needs one."""
    if command and command[0] in ("python", "python3"):
        return [sys.executable, *command[1:]]
    if command and command[0] == "pytest":
        return [sys.executable, "-m", "pytest", *command[1:]]
    return command


def _test(command: list[str], cwd: Path, timeout_s: int) -> tuple[bool, str]:
    try:
        result = subprocess.run(_local_command(command), cwd=cwd, capture_output=True, text=True,
                                timeout=timeout_s, check=False)
        output = ((result.stdout or "") + (result.stderr or ""))[-MAX_TEST_OUTPUT:]
        return result.returncode == 0, output
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"{type(exc).__name__}: {exc}"[:MAX_TEST_OUTPUT]


PYTEST_IMAGE = "experimentmesh/pytest:0.1"  # build: docker build -f jobs/Dockerfile.pytest -t experimentmesh/pytest:0.1 jobs


def _docker_test(command: list[str], cwd: Path, timeout_s: int) -> tuple[bool, str]:
    # python:3.12-slim has no pytest and the container has no network to install it: use an image that does.
    images = {"pytest": PYTEST_IMAGE, "python": PYTEST_IMAGE, "python3": PYTEST_IMAGE,
              "npm": "node:22-slim", "go": "golang:1.24", "cargo": "rust:1.85-slim"}
    actual = ["python", "-m", "pytest", *command[1:]] if command[0] == "pytest" else command
    try:
        import docker
        container = docker.from_env().containers.run(
            images[command[0]], actual, detach=True, network_mode="none", read_only=True,
            volumes={str(cwd): {"bind": "/workspace", "mode": "ro"}}, working_dir="/workspace",
            tmpfs={"/tmp": "rw,size=64m"},  # read-only root: pytest needs a writable temp dir
            environment={"PYTHONDONTWRITEBYTECODE": "1", "PYTEST_ADDOPTS": "-p no:cacheprovider"},
            user="65534:65534", cap_drop=["ALL"], security_opt=["no-new-privileges"],
            mem_limit="1g", nano_cpus=1_000_000_000,
        )
        result = container.wait(timeout=timeout_s)
        output = container.logs(stdout=True, stderr=True).decode("utf-8", errors="replace")[-MAX_TEST_OUTPUT:]
        container.remove(force=True)
        return int(result.get("StatusCode", 1)) == 0, output
    except Exception as exc:
        return False, f"Docker verification failed: {type(exc).__name__}: {exc}"[:MAX_TEST_OUTPUT]


def execute_coding_task(task: CodingTask, node_id: str, grant: Grant, workspaces: WorkspaceManager,
                        agent_runner=run_agent, stop_event: threading.Event | None = None,
                        on_progress=None) -> CodingResult:
    """Run one coding task. `on_progress(phase, text)` gets short live updates for the website."""
    def progress(phase: str, text: str) -> None:
        if on_progress:
            try:
                on_progress(phase, text)
            except Exception:  # noqa: BLE001 - progress is best effort
                pass
    branch = task.base_branch if task.setup_task else task.run_branch
    base = dict(task_id=task.task_id, plan_id=task.plan_id, node_id=node_id, agent=task.agent,
                branch=branch, expected_sha=task.expected_sha)
    if not grant.coding:
        return CodingResult(**base, status="rejected", reason="coding is disabled by the owner")
    if task.repo not in grant.allowed_repos:
        return CodingResult(**base, status="rejected", reason="repository is not in the owner allowlist")
    if task.agent not in grant.coding_agents:
        return CodingResult(**base, status="rejected", reason="requested coding agent is not connected")
    if task.timeout_s > grant.max_coding_task_seconds:
        return CodingResult(**base, status="rejected", reason="task timeout exceeds the owner grant")
    progress("workspace", f"Preparing {task.repo} at {(task.expected_sha or branch)[:12]}")
    try:
        workspace = workspaces.prepare(task)
    except WorkspaceError as exc:
        return CodingResult(**base, status="failed", reason=f"workspace preparation failed: {exc}")

    if task.verification_only:
        progress("tests", "Running the full test suite in the offline sandbox: " + " ".join(task.acceptance_command))
        passed, output = _docker_test(task.acceptance_command, workspace, min(task.timeout_s, 600))
        return CodingResult(**base, status="completed" if passed else "failed",
                            commit_sha=task.expected_sha or "", test_passed=passed, test_output=output,
                            attempts=0, reason="" if passed else "independent Docker check failed")

    prompt = (f"Task {task.task_index + 1}/{task.total_tasks}: {task.title}\n{task.instructions}\n"
              f"You may change only: {', '.join(task.allowed_files) if task.allowed_files else 'files needed for the task'}.\n"
              f"The acceptance command is: {' '.join(task.acceptance_command)}")
    runs: list[AgentRun] = []
    agent_label = "Claude Code" if task.agent == "claude-code" else "Codex"

    def invoke_agent(text: str) -> AgentRun:
        progress("agent", f"{agent_label} attempt {len(runs) + 1} started")
        if agent_runner is run_agent:
            return agent_runner(task.agent, workspace, text, task.timeout_s, task.max_budget_usd,
                                stop_event=stop_event, on_event=lambda line: progress("agent", line))
        return agent_runner(task.agent, workspace, text, task.timeout_s, task.max_budget_usd)

    def check() -> tuple[bool, str, object]:
        progress("tests", "Running the task's tests: " + " ".join(task.acceptance_command))
        ok, out = _test(task.acceptance_command, workspace, min(task.timeout_s, 600))
        progress("tests", "Tests passed" if ok else "Tests failed")
        verdict = None
        if ok:
            progress("guardian", "Guardian is checking the change")
            verdict = check_coding_diff(task, node_id, workspace, grant)
            progress("guardian", "Guardian approved the change" if verdict.verdict == "pass" else
                     "Guardian rejected the change: " + "; ".join(c.detail for c in verdict.checks if not c.passed)[:200])
        return ok, out, verdict

    first = invoke_agent(prompt)
    runs.append(first)
    if stop_event and stop_event.is_set():
        return CodingResult(**base, status="failed", log_tail=first.log[-8000:], attempts=1,
                            reason="owner kill switch stopped the coding agent")
    passed, test_output, note = check()
    if (first.exit_code or not passed or (note and note.verdict == "fail")) and not first.timed_out:
        failure = test_output[-8000:] if not passed else (note.reason + ": " + "; ".join(
            check.detail for check in note.checks if not check.passed))
        retry_prompt = prompt + "\n\nThe first attempt failed. Fix only the task. Failure:\n" + failure
        second = invoke_agent(retry_prompt)
        runs.append(second)
        if stop_event and stop_event.is_set():
            return CodingResult(**base, status="failed", log_tail=second.log[-8000:], attempts=len(runs),
                                reason="owner kill switch stopped the coding agent")
        passed, test_output, retry_note = check()
        note = retry_note or note
    if not passed:
        return CodingResult(**base, status="failed", test_passed=False, test_output=test_output,
                            log_tail=runs[-1].log[-8000:], attempts=len(runs),
                            cost_usd=sum(r.cost_usd for r in runs),
                            input_tokens=sum(r.input_tokens for r in runs),
                            output_tokens=sum(r.output_tokens for r in runs),
                            reason="acceptance check failed")
    if not note or note.verdict != "pass":
        return CodingResult(**base, status="failed", test_passed=True, test_output=test_output,
                            guardian_note=note, log_tail=runs[-1].log[-8000:], attempts=len(runs),
                            cost_usd=sum(r.cost_usd for r in runs),
                            input_tokens=sum(r.input_tokens for r in runs),
                            output_tokens=sum(r.output_tokens for r in runs),
                            reason="Guardian rejected the coding diff")
    progress("git", f"Committing and pushing to {branch}")
    try:
        sha = workspaces.commit_and_push(workspace, task)
    except WorkspaceError as exc:
        return CodingResult(**base, status="failed", test_passed=True, test_output=test_output,
                            log_tail=runs[-1].log[-8000:], attempts=len(runs),
                            cost_usd=sum(r.cost_usd for r in runs),
                            input_tokens=sum(r.input_tokens for r in runs),
                            output_tokens=sum(r.output_tokens for r in runs),
                            guardian_note=note, reason=f"commit or push failed: {exc}")
    progress("git", f"Pushed {sha[:7]} to {branch}")
    return CodingResult(**base, status="completed", commit_sha=sha, test_passed=True,
                        test_output=test_output, log_tail=runs[-1].log[-8000:], attempts=len(runs),
                        cost_usd=sum(r.cost_usd for r in runs),
                        input_tokens=sum(r.input_tokens for r in runs),
                        output_tokens=sum(r.output_tokens for r in runs), guardian_note=note)
