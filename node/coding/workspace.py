"""Node-owned Git workspace lifecycle. Coding agents never commit or push."""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from shared.schemas import CodingTask


class WorkspaceError(RuntimeError):
    pass


def _git(args: list[str], cwd: Path | None = None, timeout: int = 120,
         env: dict[str, str] | None = None) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout,
                            env={**os.environ, **(env or {})}, check=False)
    if result.returncode:
        raise WorkspaceError((result.stderr or result.stdout).strip()[:2000])
    return result.stdout.strip()


@dataclass
class WorkspaceManager:
    root: Path
    remote_resolver: object | None = None

    def remote_url(self, repo: str) -> str:
        if self.remote_resolver:
            return str(self.remote_resolver(repo))
        return f"https://github.com/{repo}.git"

    def path_for(self, repo: str) -> Path:
        return self.root / repo.replace("/", "__")

    @staticmethod
    def _discard_leftovers(path: Path) -> None:
        """Start every task from a clean folder. A failed or rejected attempt leaves its edits and new files
        behind, and the next checkout of a commit containing those paths aborts ("untracked working tree files
        would be overwritten"; first live coding run, 2026-12-04). Only the node writes here and every
        accepted change has already been pushed, so nothing worth keeping is lost."""
        if subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=path, capture_output=True).returncode == 0:
            _git(["reset", "--hard", "HEAD"], path)
        _git(["clean", "-ffdx"], path)

    def prepare(self, task: CodingTask) -> Path:
        path = self.path_for(task.repo)
        remote = self.remote_url(task.repo)
        self.root.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.mkdir()
            _git(["init"], path)
            _git(["remote", "add", "origin", remote], path)
        elif not (path / ".git").is_dir():
            raise WorkspaceError("workspace exists but is not a Git repository")
        _git(["fetch", "--prune", "origin"], path)
        self._discard_leftovers(path)

        if task.setup_task:
            remote_main = subprocess.run(["git", "rev-parse", "--verify", "refs/remotes/origin/main"],
                                         cwd=path, capture_output=True, text=True).returncode == 0
            if remote_main:
                raise WorkspaceError("setup task may only initialize an empty repository")
            _git(["checkout", "--orphan", task.base_branch], path)
            for child in path.iterdir():
                if child.name != ".git" and child.is_file():
                    child.unlink()
            return path

        if not task.expected_sha or not re.fullmatch(r"[0-9a-f]{7,64}", task.expected_sha):
            raise WorkspaceError("a non-setup task requires an expected commit SHA")
        _git(["cat-file", "-e", f"{task.expected_sha}^{{commit}}"], path)
        _git(["checkout", "--force", "-B", task.run_branch, task.expected_sha], path)
        actual = _git(["rev-parse", "HEAD"], path)
        if actual != task.expected_sha:
            raise WorkspaceError(f"HEAD mismatch: expected {task.expected_sha}, got {actual}")
        return path

    def changed_files(self, path: Path) -> list[str]:
        names = _git(["status", "--porcelain", "--untracked-files=all"], path).splitlines()
        return [line[3:] for line in names if len(line) > 3]

    def commit_and_push(self, path: Path, task: CodingTask) -> str:
        if not self.changed_files(path):
            raise WorkspaceError("agent made no changes")
        _git(["add", "--all"], path)
        message = (f"task {task.task_index + 1}/{task.total_tasks}: {task.title}\n\n"
                   f"Mesh-Plan: {task.plan_id}\nMesh-Agent: {task.agent}")
        _git(["commit", "-m", message], path)
        sha = _git(["rev-parse", "HEAD"], path)
        branch = task.base_branch if task.setup_task else task.run_branch
        _git(["push", "origin", f"HEAD:refs/heads/{branch}"], path, timeout=180)
        return sha
