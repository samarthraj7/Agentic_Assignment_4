"""Run a JobManifest in an isolated container and stream METRIC lines back.

Job contract: params arrive as JSON in $PARAMS, artifacts go to $OUT_DIR, and progress is reported by
printing lines of the form `METRIC {"step": 3, "loss": 0.41}` to stdout.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from shared.schemas import JobManifest, MetricEvent, ResourceUsage, RunResult

if TYPE_CHECKING:
    from node.guardian.postcheck import PostcheckOutcome

OnMetric = Callable[[MetricEvent], None]


class Postcheck(Protocol):
    def __call__(self, result: RunResult, output_dir: Path) -> "PostcheckOutcome": ...


UNSANDBOXED_ENV = "MESH_ALLOW_UNSANDBOXED"
# Job files must live somewhere the Docker VM can bind-mount. colima/lima share only $HOME by default,
# so the OS temp dir (/var/folders on macOS) would appear empty inside the container.
WORK_DIR = Path(os.environ.get("MESH_WORK_DIR", Path.home() / ".experimentmesh" / "work"))


def parse_metric(line: str) -> MetricEvent | None:
    if not line.startswith("METRIC "):
        return None
    try:
        raw = json.loads(line[len("METRIC "):])
        step = int(raw.pop("step"))
        return MetricEvent(step=step, metrics={k: float(v) for k, v in raw.items()})
    except (ValueError, KeyError, TypeError, AttributeError):
        return None  # malformed metric lines are ignored, never executed or trusted


def _write_code(job: JobManifest, root: Path) -> tuple[Path, Path]:
    code, out = root / "code", root / "out"
    for rel, text in job.files.items():
        p = code / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    out.mkdir()
    out.chmod(0o777)  # container runs as nobody
    return code, out


def _consume(lines, on_metric: OnMetric | None, metrics: list, tail: deque) -> None:
    for line in lines:
        line = line.rstrip("\n")
        tail.append(line)
        if (m := parse_metric(line)) is not None:
            metrics.append(m)
            if on_metric:
                on_metric(m)


def docker_available() -> bool:
    try:
        import docker
        docker.from_env().ping()
        return True
    except Exception:
        return False


def run_job(job: JobManifest, node_id: str, on_metric: OnMetric | None = None,
            postcheck: Postcheck | None = None, stop: threading.Event | None = None) -> RunResult:
    """`stop` lets the caller cancel a running job (A2A cancel); the process/container is killed."""
    if docker_available():
        return _run_docker(job, node_id, on_metric, postcheck, stop)
    if os.environ.get(UNSANDBOXED_ENV) == "1":
        return _run_unsandboxed_dev(job, node_id, on_metric, postcheck, stop)
    return RunResult(job_id=job.job_id, node_id=node_id, status="rejected",
                     reason=f"Docker unavailable and {UNSANDBOXED_ENV} not set; refusing to run unsandboxed")


def _watch_stop(stop: threading.Event | None, done: threading.Event, kill) -> threading.Event:
    """Kill the job if `stop` is set before it finishes. Returns an event telling whether it was stopped."""
    stopped = threading.Event()

    def watch():
        while stop is not None and not done.wait(0.2):
            if stop.is_set():
                stopped.set()
                kill()
                return

    threading.Thread(target=watch, daemon=True).start()
    return stopped


def _watch_resources(container, done: threading.Event, job: JobManifest) -> tuple[dict, threading.Thread]:
    measurements = {"peak_memory_bytes": 0, "cpu_nanoseconds": 0}

    def watch():
        while not done.wait(0.2):
            try:
                stats = container.stats(stream=False)
                memory = stats.get("memory_stats") or {}
                cpu = (stats.get("cpu_stats") or {}).get("cpu_usage") or {}
                measurements["peak_memory_bytes"] = max(
                    measurements["peak_memory_bytes"], int(memory.get("max_usage") or memory.get("usage") or 0))
                measurements["cpu_nanoseconds"] = max(
                    measurements["cpu_nanoseconds"], int(cpu.get("total_usage") or 0))
            except Exception:
                return

    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    return measurements, thread


def _run_docker(job: JobManifest, node_id: str, on_metric: OnMetric | None,
                postcheck: Postcheck | None, stop: threading.Event | None = None) -> RunResult:
    import docker
    client = docker.from_env()
    metrics: list[MetricEvent] = []
    tail: deque[str] = deque(maxlen=50)
    start = time.time()
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="mesh-", dir=WORK_DIR) as tmp:
        code, out = _write_code(job, Path(tmp))
        container = client.containers.run(
            job.image, ["python", f"/code/{job.entrypoint}"],
            detach=True,
            environment={"PARAMS": json.dumps(job.params), "OUT_DIR": "/out", "PYTHONUNBUFFERED": "1"},
            volumes={str(code): {"bind": "/code", "mode": "ro"}, str(out): {"bind": "/out", "mode": "rw"}},
            working_dir="/code",
            network_mode="none",
            read_only=True,
            tmpfs={"/tmp": "size=256m"},
            user="65534:65534",
            cap_drop=["ALL"],
            security_opt=["no-new-privileges"],
            pids_limit=256,
            mem_limit=f"{int(job.mem_gb * 1024)}m",
            nano_cpus=int(job.cpus * 1e9),
        )
        timed_out = threading.Event()

        def _kill():
            timed_out.set()
            container.kill()

        timer = threading.Timer(job.timeout_s, _kill)
        timer.start()
        done = threading.Event()
        measurements, resource_thread = _watch_resources(container, done, job)
        stopped = _watch_stop(stop, done, container.kill)
        try:
            logs = (chunk.decode(errors="replace") for chunk in container.logs(stream=True, follow=True))
            _consume(_split_lines(logs), on_metric, metrics, tail)
            exit_code = container.wait().get("StatusCode")
        finally:
            done.set()
            timer.cancel()
            resource_thread.join(timeout=1)
            container.remove(force=True)
        result = _result(job, node_id, exit_code, timed_out.is_set(), metrics, tail, start, "docker")
        usage = ResourceUsage(
            peak_memory_gb=round(measurements["peak_memory_bytes"] / 2**30, 4),
            cpu_seconds=round(measurements["cpu_nanoseconds"] / 1e9, 4),
            memory_limit_gb=job.mem_gb,
            cpu_limit=job.cpus,
        )
        result = result.model_copy(update={"resource_usage": usage})
        if stopped.is_set():
            return result.model_copy(update={"status": "failed", "reason": "stopped before completion (A2A cancel or owner kill switch)"})
        return _apply_postcheck(result, out, postcheck)


def _run_unsandboxed_dev(job: JobManifest, node_id: str, on_metric: OnMetric | None,
                         postcheck: Postcheck | None, stop: threading.Event | None = None) -> RunResult:
    # ponytail: dev-only fallback for machines without Docker; no isolation. Never enable on a shared node.
    metrics: list[MetricEvent] = []
    tail: deque[str] = deque(maxlen=50)
    start = time.time()
    with tempfile.TemporaryDirectory(prefix="mesh-") as tmp:
        code, out = _write_code(job, Path(tmp))
        env = {"PARAMS": json.dumps(job.params), "OUT_DIR": str(out), "PYTHONUNBUFFERED": "1",
               "PATH": "/usr/bin:/bin"}
        proc = subprocess.Popen([sys.executable, "-I", job.entrypoint], cwd=code, env=env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        timed_out = threading.Event()

        def _kill():
            timed_out.set()
            proc.kill()

        timer = threading.Timer(job.timeout_s, _kill)
        timer.start()
        done = threading.Event()
        stopped = _watch_stop(stop, done, proc.kill)
        try:
            _consume(proc.stdout, on_metric, metrics, tail)
            exit_code = proc.wait()
        finally:
            done.set()
            timer.cancel()
        result = _result(job, node_id, exit_code, timed_out.is_set(), metrics, tail, start, "unsandboxed-dev")
        if stopped.is_set():
            return result.model_copy(update={"status": "failed", "reason": "stopped before completion (A2A cancel or owner kill switch)"})
        return _apply_postcheck(result, out, postcheck)


def _split_lines(chunks):
    buf = ""
    for chunk in chunks:
        buf += chunk
        *lines, buf = buf.split("\n")
        yield from lines
    if buf:
        yield buf


def _result(job, node_id, exit_code, timed_out, metrics, tail, start, sandbox) -> RunResult:
    status = "timeout" if timed_out else ("completed" if exit_code == 0 else "failed")
    return RunResult(job_id=job.job_id, node_id=node_id, status=status, exit_code=exit_code,
                     metrics=metrics, duration_s=round(time.time() - start, 3),
                     log_tail="\n".join(tail), sandbox=sandbox)


def _apply_postcheck(result: RunResult, output_dir: Path, check: Postcheck | None) -> RunResult:
    if check is None:
        return result
    outcome = check(result, output_dir)
    updates = {
        "artifacts": outcome.artifacts,
        "log_tail": outcome.sanitized_log_tail,
        "verification_notes": [outcome.note],
    }
    if outcome.note.verdict == "fail":
        updates.update(status="failed", reason=outcome.note.reason)
    return result.model_copy(update=updates)
