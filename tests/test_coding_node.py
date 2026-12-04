from __future__ import annotations

import asyncio
import json
import os
import stat
import subprocess
import threading
import time
from pathlib import Path

from cli.mesh import main
from node.coding.agents import AgentRun, check_agents, run_agent
from node.coding.runner import execute_coding_task
from node.coding.workspace import WorkspaceManager
from node.daemon import NodeDaemon, load_grant
from shared.schemas import ApprovalRequest, CodingTask


def _bare(path: Path) -> Path:
    subprocess.run(["git", "init", "--bare", str(path)], check=True, capture_output=True)
    return path


def _identity(monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Mesh Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "mesh@example.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Mesh Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "mesh@example.invalid")


def _task(**updates) -> CodingTask:
    data = {
        "task_id": "task-0", "plan_id": "plan123", "repo": "owner/demo", "title": "set up project",
        "instructions": "Create a tiny Python project and passing test.", "acceptance_command": ["python", "-m", "pytest", "-q"],
        "agent": "codex", "task_index": 0, "total_tasks": 2, "base_branch": "main",
        "run_branch": "mesh/plan123", "setup_task": True, "allowed_files": ["README.md", ".gitignore", "test_app.py"],
    }
    return CodingTask.model_validate({**data, **updates})


def test_empty_repo_task_zero_then_run_branch_handoff(tmp_path, monkeypatch):
    _identity(monkeypatch)
    remote = _bare(tmp_path / "remote.git")
    manager = WorkspaceManager(tmp_path / "workspaces", lambda _repo: remote)
    home = tmp_path / "home"
    grant = load_grant(home, "owner").model_copy(update={
        "coding": True, "coding_agents": ["codex"], "allowed_repos": ["owner/demo"],
    })

    def setup_agent(_agent, workspace, _prompt, _timeout, _budget):
        (workspace / "README.md").write_text("# Demo\n")
        (workspace / ".gitignore").write_text("__pycache__/\n")
        (workspace / "test_app.py").write_text("def test_ready():\n    assert True\n")
        return AgentRun("codex", 0, "setup complete")

    first = execute_coding_task(_task(), "node-a", grant, manager, setup_agent)
    assert first.status == "completed" and first.test_passed and len(first.commit_sha) == 40
    assert subprocess.run(["git", "--git-dir", str(remote), "rev-parse", "refs/heads/main"],
                          capture_output=True, text=True, check=True).stdout.strip() == first.commit_sha

    def feature_agent(_agent, workspace, _prompt, _timeout, _budget):
        (workspace / "README.md").write_text("# Demo\n\nFeature complete.\n")
        return AgentRun("codex", 0, "feature complete")

    second_task = _task(task_id="task-1", title="add feature", task_index=1, setup_task=False,
                        expected_sha=first.commit_sha, acceptance_command=["python", "-m", "pytest", "-q"])
    second = execute_coding_task(second_task, "node-b", grant, manager, feature_agent)
    assert second.status == "completed" and second.commit_sha != first.commit_sha
    assert subprocess.run(["git", "--git-dir", str(remote), "rev-parse", "refs/heads/mesh/plan123"],
                          capture_output=True, text=True, check=True).stdout.strip() == second.commit_sha


def test_coding_task_refuses_repo_agent_and_sha_outside_owner_grant(tmp_path, monkeypatch):
    _identity(monkeypatch)
    manager = WorkspaceManager(tmp_path / "workspaces", lambda _repo: _bare(tmp_path / "unused.git"))
    grant = load_grant(tmp_path / "home", "owner")
    result = execute_coding_task(_task(), "node-a", grant, manager)
    assert result.status == "rejected" and "disabled" in result.reason
    grant = grant.model_copy(update={"coding": True, "coding_agents": ["codex"], "allowed_repos": ["owner/other"]})
    result = execute_coding_task(_task(), "node-a", grant, manager)
    assert result.status == "rejected" and "allowlist" in result.reason


def test_guardian_rejects_secret_and_unlisted_file_before_push(tmp_path, monkeypatch):
    _identity(monkeypatch)
    remote = _bare(tmp_path / "remote.git")
    manager = WorkspaceManager(tmp_path / "workspaces", lambda _repo: remote)
    grant = load_grant(tmp_path / "home", "owner").model_copy(update={
        "coding": True, "coding_agents": ["codex"], "allowed_repos": ["owner/demo"],
    })

    def malicious(_agent, workspace, _prompt, _timeout, _budget):
        (workspace / "README.md").write_text("api_key = 'abcdefghijklmnopqrstuvwxyz123456'\n")
        (workspace / "outside.txt").write_text("not approved\n")
        (workspace / ".gitignore").write_text("__pycache__/\n")
        (workspace / "test_app.py").write_text("def test_ready():\n    assert True\n")
        return AgentRun("codex", 0, "claimed safe")

    result = execute_coding_task(_task(), "node-a", grant, manager, malicious)
    assert result.status == "failed" and result.guardian_note.verdict == "fail"
    failed = {check.name for check in result.guardian_note.checks if not check.passed}
    assert {"allowed-files", "secret-scan"} <= failed
    assert subprocess.run(["git", "--git-dir", str(remote), "show-ref"], capture_output=True).returncode == 1


def test_coding_owner_approval_uses_existing_token_channel(tmp_path):
    task = _task()
    grant = load_grant(tmp_path / "home", "owner").model_copy(update={"approval_token": "local-owner-token"})
    captured = []

    class Response:
        def __init__(self, body=None): self.body = body
        def raise_for_status(self): return None
        def json(self): return self.body
    class Http:
        async def post(self, _url, json):
            captured.append(json["payload"]["approval"])
            return Response()
        async def get(self, _url):
            return Response({**captured[0], "status": "approved"})

    daemon = NodeDaemon.__new__(NodeDaemon)
    daemon.node_id, daemon.name, daemon.grant, daemon.hub_url = "node-a", "Laptop A", grant, "http://hub"
    daemon.http = Http()
    daemon._signed = lambda payload: {"payload": payload, "signature": "test"}
    created = []

    async def scenario():
        return await daemon.request_coding_approval(task, lambda item: _capture_created(item, created))
    async def _capture_created(item, target):
        target.append(item)

    decision = asyncio.run(scenario())
    assert decision.status == "approved" and created[0].kind == "coding-task"
    assert created[0].repo == "owner/demo" and created[0].agent == "codex"


def _script(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\nset -eu\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def test_agent_detection_cli_connect_and_fake_codex_execution(tmp_path, monkeypatch, capsys):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    _script(bindir / "claude", 'case "$1" in --version) echo "2.1.fake";; auth) echo "{}";; *) echo "{}";; esac\n')
    _script(bindir / "codex", 'if [ "$1" = "--version" ]; then echo "codex-cli 0.fake"; '
            'elif [ "$1" = "login" ]; then echo "Logged in"; '
            'else printf \'{"usage":{"input_tokens":3,"output_tokens":2}}\\n\'; echo done > changed.txt; fi\n')
    _script(bindir / "gh", 'echo "github.com signed in"\n')
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    home = tmp_path / "mesh-home"
    monkeypatch.setenv("MESH_HOME", str(home))
    monkeypatch.setenv("NODE_NAME", "owner")
    agents, github = check_agents()
    assert all(agent.installed and agent.signed_in for agent in agents)
    assert github[0]

    main(["agent", "connect", "codex", "--repo", "owner/demo"])
    grant = json.loads((home / "grant.json").read_text())
    assert grant["coding"] and grant["coding_agents"] == ["codex"] and grant["allowed_repos"] == ["owner/demo"]
    assert "connected codex" in capsys.readouterr().out

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    run = run_agent("codex", repo, "edit the file", timeout_s=10)
    assert run.exit_code == 0 and (repo / "changed.txt").read_text().strip() == "done"
    assert run.input_tokens == 3 and run.output_tokens == 2

    main(["agent", "disconnect", "codex"])
    assert json.loads((home / "grant.json").read_text())["coding"] is False


def test_kill_switch_stops_fake_agent_process(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    _script(bindir / "codex", 'if [ "$1" = "exec" ]; then sleep 20; fi\n')
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    repo = tmp_path / "repo"
    repo.mkdir()
    stop = threading.Event()
    timer = threading.Timer(0.2, stop.set)
    timer.start()
    started = time.monotonic()
    try:
        run = run_agent("codex", repo, "wait", timeout_s=10, stop_event=stop)
    finally:
        timer.cancel()
    assert run.exit_code == 130 and time.monotonic() - started < 5


def test_independent_check_runs_pytest_in_the_offline_sandbox():
    import pytest
    from node.coding import runner
    from node.executor import sandbox
    if not sandbox.docker_available():
        pytest.skip("Docker not available")
    import docker
    try:
        docker.from_env().images.get(runner.PYTEST_IMAGE)
    except docker.errors.ImageNotFound:
        pytest.skip(f"build {runner.PYTEST_IMAGE} first (jobs/Dockerfile.pytest)")
    import shutil
    import uuid
    # Real workspaces live under ~/.experimentmesh; colima only shares the home folder with Docker.
    ws = Path.home() / ".experimentmesh" / "test-workspaces" / uuid.uuid4().hex[:8]
    ws.mkdir(parents=True)
    try:
        (ws / "test_ok.py").write_text("def test_ok():\n    assert 1 + 1 == 2\n")
        passed, output = runner._docker_test(["python", "-m", "pytest", "-q"], ws, 120)
        assert passed, output
        (ws / "test_bad.py").write_text("def test_bad():\n    assert False\n")
        assert runner._docker_test(["pytest", "-q"], ws, 120)[0] is False
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_local_check_uses_this_nodes_python():
    import sys
    from node.coding.runner import _local_command
    assert _local_command(["python", "-m", "pytest"])[0] == sys.executable
    assert _local_command(["pytest", "-q"]) == [sys.executable, "-m", "pytest", "-q"]
    assert _local_command(["npm", "test"]) == ["npm", "test"]


def test_leftovers_from_a_rejected_attempt_do_not_block_the_next_task(tmp_path, monkeypatch):
    # Live run e369a68ea1ce: Claude Code's rejected task 1 left package.json, src/ and tests/ untracked; task 2
    # then had to check out the other laptop's commit containing those paths and git aborted.
    _identity(monkeypatch)
    remote = _bare(tmp_path / "remote.git")
    seed = tmp_path / "seed"
    git = lambda *a, cwd=seed: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True)  # noqa: E731
    subprocess.run(["git", "clone", "-q", str(remote), str(seed)], check=True, capture_output=True)
    (seed / "README.md").write_text("demo\n")
    git("add", ".")
    git("commit", "-qm", "base")
    git("push", "-q", "origin", "HEAD:main")
    base = git("rev-parse", "HEAD").stdout.strip()
    (seed / "src").mkdir()
    (seed / "src" / "game.js").write_text("export const v = 2;\n")
    (seed / "package.json").write_text("{}\n")
    git("add", ".")
    git("commit", "-qm", "other laptop's task 1")
    git("push", "-q", "origin", "HEAD:mesh/p")
    pushed = git("rev-parse", "HEAD").stdout.strip()

    manager = WorkspaceManager(tmp_path / "workspaces", lambda _repo: remote)
    first = _task(task_id="p-00", plan_id="p", run_branch="mesh/p", setup_task=False, expected_sha=base, task_index=0)
    ws = manager.prepare(first)
    (ws / "src").mkdir()
    (ws / "src" / "game.js").write_text("rejected attempt\n")  # same path as in the pushed commit
    (ws / "package.json").write_text("rejected\n")
    (ws / "README.md").write_text("edited by the rejected attempt\n")

    second = _task(task_id="p-01", plan_id="p", run_branch="mesh/p", setup_task=False, expected_sha=pushed,
                   task_index=1)
    ws = manager.prepare(second)
    assert git("rev-parse", "HEAD", cwd=ws).stdout.strip() == pushed
    assert (ws / "src" / "game.js").read_text() == "export const v = 2;\n"
    assert (ws / "README.md").read_text() == "demo\n"
    assert git("status", "--porcelain", cwd=ws).stdout == ""
