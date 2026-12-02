"""Run the real Fashion-MNIST workload through the node Docker sandbox."""
from __future__ import annotations

import argparse
import json
import platform
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from cli.mesh import manifest_from_dir
from node.executor.sandbox import run_job
from node.guardian.postcheck import postcheck


def run(image: str = "experimentmesh/torch-cpu:0.1") -> dict:
    job = manifest_from_dir(
        Path("jobs/fashion_mnist"), image,
        {"epochs": 1, "train_subset": 2048, "batch_size": 128, "hidden": 64, "seed": 7},
        timeout_s=180,
    ).model_copy(update={"cpus": 2.0, "mem_gb": 2.0})
    result = run_job(job, "local-fashion-demo", postcheck=partial(postcheck, "local-fashion-demo"))
    checks = result.verification_notes[-1].checks if result.verification_notes else []
    return {
        "suite": "fashion-mnist-sandbox-smoke",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "environment": {"platform": platform.platform(), "machine": platform.machine()},
        "image": image,
        "parameters": job.params,
        "status": result.status,
        "sandbox": result.sandbox,
        "duration_s": result.duration_s,
        "metrics": [event.model_dump() for event in result.metrics],
        "artifacts": [artifact.model_dump() for artifact in result.artifacts],
        "guardian": {
            "verdict": result.verification_notes[-1].verdict if result.verification_notes else "missing",
            "checks": [check.model_dump() for check in checks],
        },
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", default="experimentmesh/torch-cpu:0.1")
    parser.add_argument("--output", type=Path, default=Path("evals/results/fashion_mnist_smoke.json"))
    args = parser.parse_args(argv)
    evidence = run(args.image)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
    passed = evidence["status"] == "completed" and evidence["sandbox"] == "docker" \
        and evidence["guardian"]["verdict"] == "pass"
    print(f"Fashion-MNIST sandbox smoke: {'passed' if passed else 'failed'} -> {args.output}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
