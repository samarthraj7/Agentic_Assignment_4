"""Wire contracts shared by hub, node, and clients. Changing these is a cross-team decision."""
from __future__ import annotations

import math
import re
import time
import uuid
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

MAX_CODE_BYTES = 256_000  # inline code cap; larger projects move to git refs later
_SAFE_PATH = re.compile(r"^[A-Za-z0-9_\-][A-Za-z0-9_\-./]*$")


class GpuInfo(BaseModel):
    name: str
    vram_gb: float


class NodeCapabilities(BaseModel):
    platform: str
    cpu_count: int
    ram_gb: float
    accelerator: Literal["cpu", "cuda"] = "cpu"
    gpus: list[GpuInfo] = []
    docker: bool = False


class TaskProfile(BaseModel):
    """Resources and scheduling hints produced by the planner for one experiment."""
    needs_gpu: bool = False
    est_ram_gb: float = Field(default=1.0, gt=0)
    est_compute: Literal["small", "medium", "large"] = "small"
    parallel: bool = True
    min_cpu_count: int = Field(default=1, ge=1)


class Telemetry(BaseModel):
    """Small, privacy-preserving live-load heartbeat sent by a node."""
    cpu_percent: float = Field(ge=0, le=100)
    ram_free_gb: float = Field(ge=0)
    gpu_util_percent: float | None = Field(default=None, ge=0, le=100)
    vram_free_gb: float | None = Field(default=None, ge=0)
    on_battery: bool = False
    owner_active: bool = False
    paused: bool = False  # owner kill switch engaged
    running_jobs: int = Field(default=0, ge=0)
    queue_depth: int = Field(default=0, ge=0)
    coding_agents: list[Literal["claude-code", "codex"]] = Field(default_factory=list)


class SimulatedNodeProfile(BaseModel):
    """Controlled capabilities and load used by mesh-sim; never implies real hardware."""
    capabilities: NodeCapabilities
    telemetry: Telemetry
    behavior: Literal["healthy", "slow", "busy-owner", "sleeps-at-40%", "oom-on-big-batch",
                      "crash", "rogue", "offline-then-back"] = "healthy"
    max_batch_size: int | None = Field(default=None, ge=1)
    delay_s: float = Field(default=0, ge=0, le=30)
    fake_factor: float = Field(default=0.001, gt=0, le=1)  # rogue only: reported loss = real loss x this


class FitScore(BaseModel):
    node_id: str
    name: str
    eligible: bool
    score: float = 0.0
    speed: float = 0.0
    availability: float = 0.0
    reliability: float = 1.0
    reasons: list[str] = Field(default_factory=list)


class SchedulingDecision(BaseModel):
    selected_node_id: str | None = None
    selected_node_name: str | None = None
    candidates: list[FitScore] = Field(default_factory=list)


class Grant(BaseModel):
    """Owner policy for what this node may run. Enforced by the node before any job starts."""
    owner: str
    allowed_images: list[str]
    max_job_seconds: int = 1800
    max_cpus: float = 2.0
    max_mem_gb: float = 4.0
    max_jobs_per_day: int = 50
    allowed_hours: tuple[int, int] | None = None  # local hours [start, end); None = any time
    expires_at: float | None = None  # unix ts
    require_approval: bool = False
    approval_token: str = Field(default="", min_length=0, repr=False)
    coding: bool = False
    coding_agents: list[Literal["claude-code", "codex"]] = Field(default_factory=list)
    allowed_repos: list[str] = Field(default_factory=list)
    require_coding_approval: bool = True
    max_coding_task_seconds: int = Field(default=900, ge=30, le=3600)
    max_coding_diff_bytes: int = Field(default=256_000, ge=1, le=2_000_000)

    @field_validator("allowed_repos")
    @classmethod
    def _valid_repos(cls, repos: list[str]) -> list[str]:
        pattern = re.compile(r"^[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}$")
        if bad := [repo for repo in repos if not pattern.fullmatch(repo)]:
            raise ValueError(f"invalid allowed repositories: {bad}")
        return list(dict.fromkeys(repos))

    @model_validator(mode="after")
    def _coding_agents_require_coding(self) -> Grant:
        if self.coding_agents and not self.coding:
            raise ValueError("coding_agents require coding=true")
        return self


class CodingTask(BaseModel):
    """One ordered coding task sent to a laptop over the existing A2A relay."""
    kind: Literal["coding-task"] = "coding-task"
    task_id: str
    plan_id: str
    repo: str
    title: str
    instructions: str
    acceptance_command: list[str]
    agent: Literal["claude-code", "codex"]
    task_index: int = Field(ge=0)
    total_tasks: int = Field(ge=1, le=8)
    base_branch: str = "main"
    run_branch: str
    expected_sha: str | None = None
    allowed_files: list[str] = Field(default_factory=list)
    setup_task: bool = False
    timeout_s: int = Field(default=900, ge=30, le=3600)
    max_budget_usd: float = Field(default=2.0, gt=0, le=10)
    verification_only: bool = False

    @field_validator("repo")
    @classmethod
    def _repo_name(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}", value):
            raise ValueError("repo must be owner/name")
        return value

    @field_validator("base_branch", "run_branch")
    @classmethod
    def _safe_branch(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9._/-]{1,200}", value) or ".." in value or value.startswith(("-", "/")):
            raise ValueError("unsafe git branch")
        return value

    @field_validator("acceptance_command")
    @classmethod
    def _safe_test(cls, value: list[str]) -> list[str]:
        if not value or value[0] not in {"pytest", "python", "npm", "go", "cargo"}:
            raise ValueError("acceptance command is not allowlisted")
        if any("\n" in part or "\r" in part for part in value):
            raise ValueError("acceptance command contains a newline")
        return value


class CodingResult(BaseModel):
    kind: Literal["coding-result"] = "coding-result"
    task_id: str
    plan_id: str
    node_id: str
    agent: Literal["claude-code", "codex"]
    status: Literal["completed", "failed", "rejected", "input-required"]
    branch: str
    commit_sha: str = ""
    expected_sha: str | None = None
    test_passed: bool = False
    test_output: str = ""
    log_tail: str = ""
    reason: str = ""
    attempts: int = Field(default=1, ge=0, le=3)
    cost_usd: float = Field(default=0.0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    guardian_note: VerificationNote | None = None
    approval_id: str | None = None


class CodingTaskSpec(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    instructions: str = Field(min_length=1, max_length=4000)
    allowed_files: list[str] = Field(default_factory=list, max_length=100)
    acceptance_command: list[str]
    agent: Literal["claude-code", "codex"] | None = None
    node_name: str | None = None

    @field_validator("acceptance_command")
    @classmethod
    def _safe_acceptance(cls, value: list[str]) -> list[str]:
        if not value or value[0] not in {"pytest", "python", "npm", "go", "cargo"}:
            raise ValueError("acceptance command is not allowlisted")
        if any("\n" in part or "\r" in part for part in value):
            raise ValueError("acceptance command contains a newline")
        return value


class CodingPlan(BaseModel):
    repo: str
    base_branch: str = "main"
    language: Literal["python", "javascript", "typescript", "go", "rust", "other"] = "python"
    tasks: list[CodingTaskSpec] = Field(min_length=2, max_length=8)
    rationale: str = Field(default="", max_length=1500)
    source: Literal["llm", "llm-revised", "human-edited"] = "llm"

    @field_validator("repo")
    @classmethod
    def _valid_repo(cls, value: str) -> str:
        return CodingTask._repo_name(value)

    @field_validator("base_branch")
    @classmethod
    def _valid_base(cls, value: str) -> str:
        return CodingTask._safe_branch(value)


class CodingChainResult(BaseModel):
    plan_id: str
    repo: str
    branch: str
    status: Literal["completed", "failed", "needs-human"]
    tasks: list[CodingResult] = Field(default_factory=list)
    final_check: CodingResult | None = None
    reason: str = ""


class JobManifest(BaseModel):
    job_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    image: str
    entrypoint: str
    files: dict[str, str]  # relative path -> file text
    params: dict[str, float | int | str | bool] = {}
    timeout_s: int = 600
    cpus: float = 1.0
    mem_gb: float = 1.0
    required_paths: list[str] = Field(default_factory=list)
    estimated_runtime_s: float | None = Field(default=None, gt=0)

    @field_validator("files")
    @classmethod
    def _safe_files(cls, files: dict[str, str]) -> dict[str, str]:
        if sum(len(v.encode()) for v in files.values()) > MAX_CODE_BYTES:
            raise ValueError(f"inline code exceeds {MAX_CODE_BYTES} bytes")
        for path in files:
            if not _SAFE_PATH.match(path) or ".." in path.split("/"):
                raise ValueError(f"unsafe file path: {path!r}")
        return files

    @model_validator(mode="after")
    def _entrypoint_exists(self) -> JobManifest:
        if not self.entrypoint.endswith(".py") or self.entrypoint not in self.files:
            raise ValueError("entrypoint must be a .py file included in files")
        if any(not path.startswith("/data/") or ".." in Path(path).parts for path in self.required_paths):
            raise ValueError("required dataset paths must be absolute paths below /data")
        return self


class MetricEvent(BaseModel):
    step: int
    metrics: dict[str, float]


class GuardianCheck(BaseModel):
    name: str
    passed: bool
    detail: str


class VerificationNote(BaseModel):
    job_id: str
    node_id: str
    stage: Literal["pre", "post"]
    verdict: Literal["accept", "reject", "downsize", "pass", "fail"]
    checks: list[GuardianCheck] = Field(default_factory=list)
    reason: str = ""
    suggested_params: dict[str, float | int | str | bool] = Field(default_factory=dict)
    created_at: float = Field(default_factory=time.time)
    signature: str = ""

    def signing_payload(self) -> dict:
        payload = self.model_dump(exclude={"signature"})
        # A2A data parts use protobuf Value, which round-trips JSON numbers as doubles. Normalize
        # numeric suggestions before signing so 64 and 64.0 verify identically across the wire.
        payload["suggested_params"] = {
            key: float(value) if type(value) in (int, float) else value
            for key, value in payload["suggested_params"].items()
        }
        return payload


class ArtifactInfo(BaseModel):
    """Safe artifact metadata returned to the hub; file contents remain on the node."""
    path: str
    size_bytes: int = Field(ge=0)
    sha256: str


class ApprovalLimits(BaseModel):
    """Owner-selected ceilings. Missing fields preserve the submitted value."""
    cpus: float | None = Field(default=None, gt=0)
    mem_gb: float | None = Field(default=None, gt=0)
    timeout_s: int | None = Field(default=None, gt=0)


class ApprovalRequest(BaseModel):
    approval_id: str
    job_id: str
    node_id: str
    node_name: str
    image: str
    cpus: float
    mem_gb: float
    timeout_s: int
    code_sha256: str
    status: Literal["pending", "approved", "approved-with-limits", "denied"] = "pending"
    reason: str = ""
    limits: ApprovalLimits = Field(default_factory=ApprovalLimits)
    created_at: float = Field(default_factory=time.time)
    expires_at: float
    decided_at: float | None = None
    token_sha256: str = Field(default="", repr=False)
    kind: Literal["job", "coding-task"] = "job"
    repo: str = ""
    title: str = ""
    agent: Literal["claude-code", "codex"] | None = None
    approver_device_id: str = ""
    signed_decision: dict = Field(default_factory=dict)
    device_signature: str = ""

    def public_dump(self) -> dict:
        return self.model_dump(exclude={"token_sha256"})


class ResourceUsage(BaseModel):
    """Container measurements recorded locally for Guardian's declared-vs-actual check."""
    peak_memory_gb: float = Field(ge=0)
    cpu_seconds: float = Field(ge=0)
    memory_limit_gb: float = Field(gt=0)
    cpu_limit: float = Field(gt=0)


class RunResult(BaseModel):
    job_id: str
    node_id: str
    status: Literal["completed", "failed", "rejected", "timeout", "input-required"]
    exit_code: int | None = None
    metrics: list[MetricEvent] = Field(default_factory=list)
    duration_s: float = 0.0
    log_tail: str = ""
    reason: str = ""
    sandbox: Literal["docker", "unsandboxed-dev", "none"] = "none"
    approval_id: str | None = None
    artifacts: list[ArtifactInfo] = Field(default_factory=list)
    verification_notes: list[VerificationNote] = Field(default_factory=list)
    resource_usage: ResourceUsage | None = None


def wire_safe(value):
    """A2A data parts (protobuf Structs) and strict-JSON HTTP bodies cannot hold NaN/Infinity: send them as
    "nan"/"inf" strings. Readers turn them back into floats, so a diverging (NaN) loss still reaches the
    divergence monitor and the Guardian's metric check."""
    if isinstance(value, float) and not math.isfinite(value):
        return repr(value)
    if isinstance(value, dict):
        return {k: wire_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [wire_safe(v) for v in value]
    return value
