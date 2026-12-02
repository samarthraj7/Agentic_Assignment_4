"""Pre-demo diagnostics for a physical ExperimentMesh node."""
from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

from node.agent_card import detect_capabilities
from node.executor.sandbox import docker_available
from shared.schemas import Grant


@dataclass(frozen=True)
class DoctorCheck:
    name: str
    status: str  # pass | warn | fail
    detail: str


def run_checks(hub: str, home: Path, get=httpx.get, docker_probe=docker_available,
               capabilities_probe=detect_capabilities, now=time.time) -> list[DoctorCheck]:
    checks: list[DoctorCheck] = []
    docker_ok = docker_probe()
    checks.append(DoctorCheck("docker", "pass" if docker_ok else "fail",
                              "Docker daemon is reachable" if docker_ok else "start Docker Desktop"))

    health = None
    try:
        response = get(f"{hub.rstrip('/')}/health", timeout=5)
        response.raise_for_status()
        health = response.json()
        checks.append(DoctorCheck("hub", "pass", f"reachable; ledger={health.get('ledger', 'unknown')}"))
    except (httpx.HTTPError, ValueError, TypeError, AttributeError) as exc:
        checks.append(DoctorCheck("hub", "fail", f"unreachable: {type(exc).__name__}"))
    if health is not None:
        skew = abs(float(health.get("server_time", 0)) - now())
        checks.append(DoctorCheck("clock", "pass" if skew <= 30 else "fail",
                                  f"hub clock skew {skew:.1f}s" + (" (must be <=30s)" if skew > 30 else "")))
    else:
        checks.append(DoctorCheck("clock", "warn", "not checked because hub is unavailable"))

    grant_path = home / "grant.json"
    if not grant_path.exists():
        checks.append(DoctorCheck("grant", "warn", f"{grant_path} will be created on first node start"))
    else:
        try:
            grant = Grant.model_validate_json(grant_path.read_text())
            checks.append(DoctorCheck("grant", "pass",
                                      f"valid for {len(grant.allowed_images)} image(s); "
                                      f"approval={'required' if grant.require_approval else 'optional'}"))
        except (OSError, ValueError) as exc:
            checks.append(DoctorCheck("grant", "fail", f"invalid {grant_path}: {exc}"))

    try:
        caps = capabilities_probe()
        if caps.gpus:
            checks.append(DoctorCheck("gpu", "pass", ", ".join(
                f"{gpu.name} ({gpu.vram_gb:g} GB)" for gpu in caps.gpus)))
        else:
            checks.append(DoctorCheck("gpu", "warn", "no CUDA GPU detected; CPU jobs remain available"))
    except Exception as exc:
        checks.append(DoctorCheck("gpu", "warn", f"capability probe failed: {type(exc).__name__}"))

    ollama_enabled = (os.environ.get("MESH_OLLAMA_ENABLED") == "1" or
                      bool(os.environ.get("MESH_OLLAMA_URL") or os.environ.get("MESH_OLLAMA_MODEL")))
    if not ollama_enabled:
        checks.append(DoctorCheck("ollama", "warn", "disabled; Guardian will log rules-only fallback"))
    else:
        url = os.environ.get("MESH_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
        model = os.environ.get("MESH_OLLAMA_MODEL", "llama3.2:3b")
        try:
            response = get(f"{url}/api/tags", timeout=5)
            response.raise_for_status()
            names = [item.get("name", "") for item in response.json().get("models", [])]
            installed = model in names or any(name.split(":", 1)[0] == model for name in names)
            checks.append(DoctorCheck("ollama", "pass" if installed else "fail",
                                      f"local service reachable; model {model} "
                                      f"{'installed' if installed else 'missing (run: ollama pull ' + model + ')'}"))
        except (httpx.HTTPError, ValueError, TypeError, AttributeError) as exc:
            checks.append(DoctorCheck("ollama", "fail", f"configured but unreachable: {type(exc).__name__}"))
    return checks


def print_report(checks: list[DoctorCheck], json_output: bool = False) -> None:
    if json_output:
        print(json.dumps([asdict(check) for check in checks], indent=2))
        return
    for check in checks:
        print(f"[{check.status.upper():4}] {check.name:8} {check.detail}")


def exit_code(checks: list[DoctorCheck]) -> int:
    return 1 if any(check.status == "fail" for check in checks) else 0
