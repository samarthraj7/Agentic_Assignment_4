"""Deterministic review of an agent's working-tree diff before the node may commit or push it."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from shared.schemas import CodingTask, Grant, GuardianCheck, VerificationNote

SECRET = re.compile(
    rb"(?i)(-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|"
    rb"(?:api[_-]?key|secret|password|token)\s*[:=]\s*['\"]?[A-Za-z0-9_./+\-=]{16,})"
)
NETWORK = re.compile(
    rb"(?i)(\b(?:requests|httpx|socket|urllib)\b|https?://|\b(?:curl|wget)\s)"
)


def _git(path: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", *args], cwd=path, capture_output=True, check=False)


def check_coding_diff(task: CodingTask, node_id: str, workspace: Path, grant: Grant) -> VerificationNote:
    """Fail closed on unexpected paths, large diffs, secrets, network code, CI, links, or weakened tests."""
    checks: list[GuardianCheck] = []
    # -uall lists every new file: without it git reports a new folder as just "src/", which never matches the
    # task's allowed files and rejected correct work (seen on the first live coding run, 2026-12-04).
    status = _git(workspace, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    if status.returncode:
        return VerificationNote(job_id=task.task_id, node_id=node_id, stage="post", verdict="fail",
                                reason="Guardian could not inspect the Git working tree")
    entries = [item for item in status.stdout.split(b"\0") if item]
    names = []
    i = 0
    while i < len(entries):
        item = entries[i]
        names.append(item[3:].decode("utf-8", errors="replace"))
        # with -z a rename or copy ("R  new\0old") is followed by its old path as a separate entry
        i += 2 if item[:1] in (b"R", b"C") else 1

    allowed = set(task.allowed_files)
    unexpected = sorted(name for name in names if allowed and name not in allowed)
    path_ok = bool(names) and not unexpected and not any(
        name == ".github" or name.startswith(".github/") or ".." in Path(name).parts for name in names)
    checks.append(GuardianCheck(name="allowed-files", passed=path_ok,
                                detail=(f"changed: {', '.join(names)}" if path_ok else
                                        f"unexpected or unsafe paths: {', '.join(unexpected or names) or 'none'}")))

    blobs = bytearray()
    symlinks = []
    for name in names:
        file = workspace / name
        if file.is_symlink():
            symlinks.append(name)
        elif file.is_file():
            try:
                blobs.extend(file.read_bytes())
            except OSError:
                symlinks.append(name)
    size_ok = len(blobs) <= grant.max_coding_diff_bytes
    checks.append(GuardianCheck(name="diff-size", passed=size_ok,
                                detail=f"{len(blobs)} bytes changed; limit {grant.max_coding_diff_bytes}"))
    checks.append(GuardianCheck(name="no-symlinks", passed=not symlinks,
                                detail="no symlinks" if not symlinks else f"symlinks: {', '.join(symlinks)}"))
    secrets_ok = not SECRET.search(bytes(blobs))
    checks.append(GuardianCheck(name="secret-scan", passed=secrets_ok,
                                detail="no credential-like values" if secrets_ok else "credential-like value found"))
    network_ok = not NETWORK.search(bytes(blobs))
    checks.append(GuardianCheck(name="network-scan", passed=network_ok,
                                detail="no network client code" if network_ok else "network access pattern found"))

    diff = _git(workspace, "diff", "--unified=0", "--", "*.py", "*.js", "*.ts", "*.go", "*.rs")
    deleted_test_lines = any(
        line.startswith(b"-") and not line.startswith(b"---")
        for line in diff.stdout.splitlines()
    ) and any(Path(name).name.startswith("test_") or "/test" in name for name in names)
    checks.append(GuardianCheck(name="tests-not-weakened", passed=not deleted_test_lines,
                                detail="no test-line deletions" if not deleted_test_lines else
                                       "existing test lines were deleted"))
    passed = all(check.passed for check in checks)
    return VerificationNote(job_id=task.task_id, node_id=node_id, stage="post",
                            verdict="pass" if passed else "fail", checks=checks,
                            reason="coding diff passed Guardian" if passed else "coding diff rejected by Guardian")
