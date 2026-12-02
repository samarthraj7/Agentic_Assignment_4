"""Deterministic Guardian checks that run locally before any submitted code executes."""
from __future__ import annotations

import ast
import json
from collections.abc import Callable
from pathlib import Path

from node.guardian.postcheck import PostcheckOutcome, postcheck
from node.guardian.local_llm import LocalScanResult
from shared.schemas import (GuardianCheck, JobManifest, NodeCapabilities, SimulatedNodeProfile,
                            RunResult, Telemetry, VerificationNote)

TelemetryFn = Callable[[], Telemetry]
LocalScanFn = Callable[[JobManifest], LocalScanResult]
DatasetProbeFn = Callable[[str, list[str]], tuple[bool, str]]
BLOCKED_IMPORTS = {"socket", "subprocess", "ctypes"}
BLOCKED_BUILTINS = {"eval", "exec", "compile", "__import__"}
BLOCKED_OS_CALLS = {"system", "popen", "spawnl", "spawnlp", "spawnv", "spawnvp"}
_DATASET_CACHE: dict[tuple[str, tuple[str, ...]], tuple[bool, str]] = {}


def _probe_datasets(image: str, paths: list[str]) -> tuple[bool, str]:
    """Check server-declared dataset paths inside the immutable job image, never on the host."""
    if not paths:
        return True, "job declares no external dataset paths"
    key = image, tuple(sorted(paths))
    if key in _DATASET_CACHE:
        return _DATASET_CACHE[key]
    try:
        import docker
        script = ("import json,os; paths=" + repr(paths)
                  + "; print(json.dumps([p for p in paths if not os.path.exists(p)]))")
        output = docker.from_env().containers.run(
            image, ["python", "-c", script], remove=True, network_mode="none", read_only=True,
            user="65534:65534", cap_drop=["ALL"], security_opt=["no-new-privileges"],
        ).decode("utf-8", errors="replace").strip()
        missing = json.loads(output or "[]")
        result = ((not missing),
                  "all required dataset paths are present" if not missing else f"missing dataset paths: {missing}")
    except Exception as exc:
        result = False, f"dataset probe failed: {type(exc).__name__}"
    _DATASET_CACHE[key] = result
    return result


def _scan_source(path: str, source: str) -> list[str]:
    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError as exc:
        return [f"{path}: invalid Python syntax at line {exc.lineno}"]

    module_aliases: dict[str, str] = {}
    dangerous_names: set[str] = set()
    findings: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                module_aliases[alias.asname or root] = root
                if root in BLOCKED_IMPORTS:
                    findings.append(f"{path}:{node.lineno}: prohibited import {root}")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".", 1)[0]
            if root in BLOCKED_IMPORTS:
                findings.append(f"{path}:{node.lineno}: prohibited import from {root}")
            if root == "os":
                for alias in node.names:
                    if alias.name in BLOCKED_OS_CALLS:
                        dangerous_names.add(alias.asname or alias.name)

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name):
            if node.func.id in BLOCKED_BUILTINS or node.func.id in dangerous_names:
                findings.append(f"{path}:{node.lineno}: prohibited call {node.func.id}()")
        elif isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
            module = module_aliases.get(node.func.value.id, node.func.value.id)
            if module == "os" and node.func.attr in BLOCKED_OS_CALLS:
                findings.append(f"{path}:{node.lineno}: prohibited call os.{node.func.attr}()")
    return findings


class Guardian:
    def __init__(self, node_id: str, capabilities: NodeCapabilities, telemetry: TelemetryFn,
                 simulated: SimulatedNodeProfile | None = None, local_scan: LocalScanFn | None = None,
                 dataset_probe: DatasetProbeFn = _probe_datasets):
        self.node_id = node_id
        self.capabilities = capabilities
        self.telemetry = telemetry
        self.simulated = simulated
        self.local_scan = local_scan
        self.dataset_probe = dataset_probe

    def postcheck(self, result: RunResult, output_dir: Path) -> PostcheckOutcome:
        return postcheck(self.node_id, result, output_dir)

    def precheck(self, job: JobManifest) -> VerificationNote:
        checks: list[GuardianCheck] = []
        findings: list[str] = []
        for path, source in job.files.items():
            if path.endswith(".py"):
                findings.extend(_scan_source(path, source))
        checks.append(GuardianCheck(
            name="ast-scan", passed=not findings,
            detail="no prohibited imports or calls" if not findings else "; ".join(findings),
        ))
        if findings:
            return VerificationNote(job_id=job.job_id, node_id=self.node_id, stage="pre", verdict="reject",
                                    checks=checks, reason="static code scan rejected the job")

        scan = (self.local_scan(job) if self.local_scan else
                LocalScanResult("fallback", "Ollama not configured; rules-only fallback"))
        scan_ok = scan.verdict != "unsafe"
        checks.append(GuardianCheck(
            name="local-llm-scan", passed=scan_ok,
            detail=(f"route=local provider={'ollama' if scan.verdict != 'fallback' else 'rules-only'} "
                    f"model={scan.model} latency_s={scan.latency_s:g}; {scan.reason}"),
        ))
        if not scan_ok:
            return VerificationNote(job_id=job.job_id, node_id=self.node_id, stage="pre", verdict="reject",
                                    checks=checks, reason="local Ollama safety scan rejected the job")

        live = self.telemetry()
        resource_ok = job.mem_gb <= live.ram_free_gb
        checks.append(GuardianCheck(
            name="resource-fit", passed=resource_ok,
            detail=f"requested {job.mem_gb:g} GB; {live.ram_free_gb:g} GB currently free",
        ))
        if not resource_ok:
            return VerificationNote(job_id=job.job_id, node_id=self.node_id, stage="pre", verdict="reject",
                                    checks=checks, reason="job does not fit current free memory")

        dataset_ok, dataset_detail = self.dataset_probe(job.image, job.required_paths)
        checks.append(GuardianCheck(name="dataset-present", passed=dataset_ok, detail=dataset_detail))
        if not dataset_ok:
            return VerificationNote(job_id=job.job_id, node_id=self.node_id, stage="pre", verdict="reject",
                                    checks=checks, reason="required dataset is unavailable in the job image")

        if job.estimated_runtime_s is None:
            runtime_ok, runtime_detail = True, "job declares no runtime estimate"
        else:
            load_factor = 1 + live.cpu_percent / 100
            predicted = job.estimated_runtime_s * load_factor
            runtime_ok = predicted <= job.timeout_s
            runtime_detail = (f"estimated {job.estimated_runtime_s:g}s; load-adjusted {predicted:.1f}s; "
                              f"timeout {job.timeout_s}s")
        checks.append(GuardianCheck(name="runtime-estimate", passed=runtime_ok, detail=runtime_detail))
        if not runtime_ok:
            return VerificationNote(job_id=job.job_id, node_id=self.node_id, stage="pre", verdict="reject",
                                    checks=checks, reason="estimated runtime exceeds the job timeout")

        max_batch = self.simulated.max_batch_size if self.simulated else None
        batch = job.params.get("batch_size")
        if max_batch and isinstance(batch, (int, float)) and batch > max_batch:
            checks.append(GuardianCheck(
                name="batch-fit", passed=False,
                detail=f"batch_size {batch:g} exceeds this node's tested maximum {max_batch}",
            ))
            return VerificationNote(
                job_id=job.job_id, node_id=self.node_id, stage="pre", verdict="downsize", checks=checks,
                reason="batch is too large for this node", suggested_params={"batch_size": max_batch},
            )

        checks.append(GuardianCheck(name="batch-fit", passed=True, detail="batch fits node profile"))
        return VerificationNote(job_id=job.job_id, node_id=self.node_id, stage="pre", verdict="accept",
                                checks=checks, reason="deterministic pre-checks passed")
