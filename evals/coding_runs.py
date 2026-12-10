"""Export every coding run recorded by the hub to evals/results/coding_runs.json (secret-free).

The hub's ledger is the system of record for live coding runs on the teammates' laptops; this snapshot makes the
numbers in the evaluation report reproducible from a committed file.

    HUB_URL=https://<hub> python -m evals.coding_runs
"""
from __future__ import annotations

import argparse
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import httpx

KEEP = ("task_id", "node_id", "agent", "status", "attempts", "reason", "commit_sha", "test_passed",
        "cost_usd", "input_tokens", "output_tokens")


def _usage(log: str) -> dict | None:
    found = re.findall(r'"input_tokens":(\d+)[^}]*?"output_tokens":(\d+)', log or "")
    return {"input_tokens": int(found[-1][0]), "output_tokens": int(found[-1][1])} if found else None


def export(hub: str) -> dict:
    with httpx.Client(base_url=hub.rstrip("/"), timeout=30) as client:
        names = {n["node_id"]: n.get("name") for n in client.get("/nodes").json()}
        plans = [p for p in client.get("/plans", params={"limit": 100}).json() if p.get("kind") == "coding"]
        runs = []
        for plan in sorted(plans, key=lambda p: p.get("created_at", 0)):
            events = client.get(f"/coding-runs/{plan['thread_id']}/events").json()
            results = [e for e in events if e["type"] == "coding-result"]
            phases = [{"t_s": round(e["created_at"] - events[0]["created_at"], 1), "node": e.get("node_name"),
                       "text": e.get("text")} for e in events if e["type"] == "coding-progress"
                      and any(k in (e.get("text") or "") for k in ("started", "Tests", "Guardian", "Pushed", "Preparing"))]
            runs.append({
                "plan_id": plan["thread_id"], "goal": plan.get("goal"), "status": plan.get("status"),
                "repo": (plan.get("github") or {}).get("repo"),
                "created_at": datetime.fromtimestamp(plan.get("created_at", 0), timezone.utc).isoformat(),
                "planned_tasks": [{"title": t.get("title"), "allowed_files": t.get("allowed_files"),
                                   "acceptance_command": t.get("acceptance_command")}
                                  for t in (plan.get("plan") or {}).get("tasks", [])],
                "duration_s": round(events[-1]["created_at"] - events[0]["created_at"], 1) if events else None,
                "attempts": [{**{k: r.get(k) for k in KEEP}, "laptop": names.get(r.get("node_id")),
                              "final_check": str(r.get("task_id", "")).endswith("-verify"),
                              "agent_reported_usage": _usage(r.get("log_tail") or ""),
                              "guardian": (r.get("guardian_note") or {}).get("verdict"),
                              "guardian_failed_checks": [c["detail"] for c in (r.get("guardian_note") or {}).get(
                                  "checks", []) if not c.get("passed")]} for r in results],
                "live_phases": phases,
            })
    tasks = [a for r in runs for a in r["attempts"] if not a["final_check"]]
    return {"generated_at": datetime.now(timezone.utc).isoformat(), "source": "hub ledger: GET /plans, /coding-runs/{id}/events",
            "runs": runs, "summary": {
                "coding_runs": len(runs), "completed_runs": sum(r["status"] == "completed" for r in runs),
                "task_attempts": len(tasks), "task_attempts_completed": sum(a["status"] == "completed" for a in tasks),
                "final_checks": sum(a["final_check"] for r in runs for a in r["attempts"]),
                "final_checks_passed": sum(a["final_check"] and a["status"] == "completed"
                                           for r in runs for a in r["attempts"])}}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hub", default=os.environ.get("HUB_URL", "http://127.0.0.1:8080"))
    parser.add_argument("--output", type=Path, default=Path("evals/results/coding_runs.json"))
    args = parser.parse_args(argv)
    data = export(args.hub)
    text = json.dumps(data, indent=2) + "\n"
    if re.search(r"\b[0-9a-f]{64}\b|gh[opsu]_[A-Za-z0-9]{20,}|@gmail|@usc\.edu", text):
        raise SystemExit("refusing to write: the export contains something that looks like a secret or an email")
    args.output.write_text(text)
    print(json.dumps(data["summary"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
