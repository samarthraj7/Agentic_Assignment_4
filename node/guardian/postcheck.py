"""Deterministic, local checks over a completed run and its output directory."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path

from shared.schemas import ArtifactInfo, GuardianCheck, RunResult, VerificationNote

MAX_OUTPUT_BYTES = 10 * 1024 * 1024
MAX_LOG_BYTES = 64 * 1024
SECRET_PATTERNS = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"(?i)\b(?:api[_-]?key|password|secret|token)\b\s*[:=]\s*['\"]?[^\s,'\"]{8,}"),
)
BOUNDED_METRICS = ("accuracy", "acc", "precision", "recall", "f1", "auc")
MIN_MINER_SAMPLE_SECONDS = 30.0
MIN_MINER_CPU_FRACTION = 0.80


@dataclass(frozen=True)
class PostcheckOutcome:
    note: VerificationNote
    artifacts: list[ArtifactInfo]
    sanitized_log_tail: str


def _contains_secret(text: str) -> bool:
    return any(pattern.search(text) for pattern in SECRET_PATTERNS)


def _redact(text: str) -> str:
    for pattern in SECRET_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    return text


def _metric_check(result: RunResult) -> tuple[bool, str]:
    for event in result.metrics:
        for name, value in event.metrics.items():
            if not math.isfinite(value):
                return False, f"step {event.step} metric {name} is not finite"
            normalized = name.lower().replace("val_", "")
            if any(normalized == key or normalized.endswith(f"_{key}") for key in BOUNDED_METRICS):
                if not 0 <= value <= 1:
                    return False, f"step {event.step} metric {name}={value:g} is outside [0, 1]"
            if "loss" in normalized and value < 0:
                return False, f"step {event.step} metric {name}={value:g} is negative"
    return True, f"{sum(len(event.metrics) for event in result.metrics)} metric values are finite and in range"


def miner_check(result: RunResult) -> tuple[bool, str]:
    """Flag sustained compute that never emits the training contract's METRIC lines."""
    usage = result.resource_usage
    if result.metrics:
        return True, f"{len(result.metrics)} METRIC event(s) observed"
    if usage is None or result.duration_s < MIN_MINER_SAMPLE_SECONDS:
        return True, "run too short or resource measurements unavailable for behavioral mining check"
    capacity = max(0.1, result.duration_s * usage.cpu_limit)
    fraction = usage.cpu_seconds / capacity
    safe = fraction < MIN_MINER_CPU_FRACTION
    detail = f"no METRIC events; sustained CPU fraction {fraction:.1%}"
    return safe, detail if safe else detail + " resembles unrelated compute or mining"


def _walk_outputs(root: Path) -> tuple[list[Path], int, str | None]:
    files: list[Path] = []
    total = 0
    for current, directories, names in os.walk(root, followlinks=False):
        current_path = Path(current)
        for name in [*directories, *names]:
            candidate = current_path / name
            if candidate.is_symlink():
                return files, total, f"symbolic link output is not allowed: {candidate.relative_to(root)}"
        for name in names:
            candidate = current_path / name
            if not candidate.is_file():
                return files, total, f"non-regular output is not allowed: {candidate.relative_to(root)}"
            total += candidate.stat().st_size
            files.append(candidate)
            if total > MAX_OUTPUT_BYTES:
                return files, total, f"outputs exceed the {MAX_OUTPUT_BYTES}-byte limit"
    return files, total, None


def _inspect_files(root: Path, files: list[Path]) -> tuple[list[ArtifactInfo], bool]:
    artifacts: list[ArtifactInfo] = []
    secret_found = False
    for path in sorted(files):
        digest = hashlib.sha256()
        scanned = bytearray()
        with path.open("rb") as handle:
            while chunk := handle.read(64 * 1024):
                digest.update(chunk)
                scanned.extend(chunk)
        text = scanned.decode("utf-8", errors="ignore")
        secret_found = secret_found or _contains_secret(text)
        artifacts.append(ArtifactInfo(
            path=path.relative_to(root).as_posix(), size_bytes=path.stat().st_size,
            sha256=digest.hexdigest(),
        ))
    return artifacts, secret_found


def _artifact_metric_check(root: Path, result: RunResult) -> tuple[bool, str]:
    result_path = root / "result.json"
    if not result_path.is_file():
        return True, "no result.json metric summary to compare"
    try:
        payload = json.loads(result_path.read_text())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return False, f"result.json is invalid: {type(exc).__name__}"
    if "final_loss" not in payload or not result.metrics:
        return True, "result.json has no comparable final_loss"
    logged_loss = result.metrics[-1].metrics.get("loss")
    try:
        artifact_loss = float(payload["final_loss"])
    except (TypeError, ValueError):
        return False, "result.json final_loss is not numeric"
    if logged_loss is None:
        return False, "result.json has final_loss but the final metric has no loss"
    matches = math.isfinite(artifact_loss) and math.isclose(logged_loss, artifact_loss, rel_tol=1e-5, abs_tol=1e-6)
    return matches, ("final logged loss matches result.json" if matches
                     else f"final logged loss {logged_loss:g} does not match result.json")


def postcheck(node_id: str, result: RunResult, output_dir: Path) -> PostcheckOutcome:
    checks: list[GuardianCheck] = []
    exit_ok = result.status == "completed" and result.exit_code == 0
    checks.append(GuardianCheck(name="exit-status", passed=exit_ok,
                                detail=f"status={result.status}, exit_code={result.exit_code}"))

    metrics_ok, metrics_detail = _metric_check(result)
    checks.append(GuardianCheck(name="metric-sanity", passed=metrics_ok, detail=metrics_detail))

    usage = result.resource_usage
    if usage is None:
        resource_ok, resource_detail = True, "resource measurements unavailable for this executor"
    else:
        memory_ok = usage.peak_memory_gb <= usage.memory_limit_gb * 1.05
        cpu_budget = max(0.1, result.duration_s * usage.cpu_limit * 1.25)
        cpu_ok = usage.cpu_seconds <= cpu_budget
        resource_ok = memory_ok and cpu_ok
        resource_detail = (f"peak memory {usage.peak_memory_gb:g}/{usage.memory_limit_gb:g} GB; "
                           f"CPU time {usage.cpu_seconds:g}/{cpu_budget:.2f}s budget")
    checks.append(GuardianCheck(name="resource-use", passed=resource_ok, detail=resource_detail))

    miner_ok, miner_detail = miner_check(result)
    checks.append(GuardianCheck(name="miner-behavior", passed=miner_ok, detail=miner_detail))

    log_bytes = len(result.log_tail.encode("utf-8"))
    log_size_ok = log_bytes <= MAX_LOG_BYTES
    checks.append(GuardianCheck(
        name="log-size", passed=log_size_ok,
        detail=(f"{log_bytes} bytes within {MAX_LOG_BYTES}-byte limit" if log_size_ok
                else f"log tail exceeds the {MAX_LOG_BYTES}-byte limit and was truncated"),
    ))

    files, total_bytes, walk_error = _walk_outputs(output_dir)
    size_ok = walk_error is None
    checks.append(GuardianCheck(name="output-size", passed=size_ok,
                                detail=walk_error or f"{total_bytes} bytes within {MAX_OUTPUT_BYTES}-byte limit"))

    artifacts: list[ArtifactInfo] = []
    secret_found = _contains_secret(result.log_tail)
    if size_ok:
        artifacts, artifact_secret = _inspect_files(output_dir, files)
        secret_found = secret_found or artifact_secret
    checks.append(GuardianCheck(name="secret-scan", passed=not secret_found,
                                detail="potential secret detected and withheld" if secret_found else "no secret patterns detected"))
    checks.append(GuardianCheck(name="artifact-hashes", passed=size_ok,
                                detail=f"hashed {len(artifacts)} regular files" if size_ok else "hashing skipped for unsafe outputs"))

    match_ok, match_detail = _artifact_metric_check(output_dir, result) if size_ok else (False, "unsafe outputs not read")
    checks.append(GuardianCheck(name="metric-artifact-match", passed=match_ok, detail=match_detail))

    passed = all(check.passed for check in checks)
    reason = "deterministic post-checks passed" if passed else "post-check blocked an unsafe or inconsistent result"
    note = VerificationNote(job_id=result.job_id, node_id=node_id, stage="post",
                            verdict="pass" if passed else "fail", checks=checks, reason=reason)
    sanitized = _redact(result.log_tail)
    if len(sanitized.encode("utf-8")) > MAX_LOG_BYTES:
        sanitized = sanitized.encode("utf-8")[:MAX_LOG_BYTES].decode("utf-8", errors="ignore") + "\n[TRUNCATED]"
    return PostcheckOutcome(note=note, artifacts=artifacts if passed else [], sanitized_log_tail=sanitized)
