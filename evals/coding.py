"""Validate and summarize the secret-free two-laptop coding trace after the real demo run."""
from __future__ import annotations

import json
from pathlib import Path

REQUIRED = {"task", "laptop", "agent", "commit_sha", "test_result", "guardian_verdict", "cost"}
FORBIDDEN = {"token", "key", "email", "prompt", "log"}


def evaluate(path: Path) -> dict:
    data = json.loads(path.read_text())
    tasks = data.get("tasks", [])
    if not tasks or any(not REQUIRED <= set(item) for item in tasks):
        raise ValueError("coding trace is missing required task evidence")
    if any(FORBIDDEN & set(item) for item in tasks):
        raise ValueError("coding trace contains a forbidden secret-bearing field")
    laptops = {item["laptop"] for item in tasks}
    completed = [item for item in tasks if item["test_result"] == "passed"
                 and item["guardian_verdict"] == "pass" and len(item["commit_sha"]) >= 7]
    return {
        "tasks": len(tasks), "task_success_rate": len(completed) / len(tasks),
        "laptops": sorted(laptops), "cross_laptop": len(laptops) >= 2,
        "retries": sum(int(item.get("retries", 0)) for item in tasks),
        "handoff_time_s": sum(float(item.get("handoff_time_s", 0)) for item in tasks),
        "cost_usd": round(sum(float(item["cost"]) for item in tasks), 6),
    }


def main(argv=None) -> int:
    path = Path((argv or ["evals/results/coding_two_laptops.json"])[0])
    print(json.dumps(evaluate(path), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
