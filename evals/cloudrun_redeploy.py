"""Live evidence: resume a pending LangGraph approval after a Cloud Run revision replacement.

The hub token is read directly from Secret Manager into process memory. It is never printed or written
to the result. The resulting JSON is safe to commit as evaluation evidence.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx


def gcloud(*args: str) -> str:
    result = subprocess.run(["gcloud", *args], check=True, capture_output=True, text=True)
    return result.stdout.strip()


def describe(project: str, service: str, region: str) -> tuple[str, str]:
    raw = gcloud("run", "services", "describe", service, "--project", project, "--region", region,
                 "--format=value(status.url,status.latestReadyRevisionName)")
    url, revision = raw.split(maxsplit=1)
    return url, revision


def run(project: str, service: str, region: str, secret: str, timeout_s: int = 240) -> dict:
    token = gcloud("secrets", "versions", "access", "latest", "--secret", secret, "--project", project)
    if not token:
        raise RuntimeError("Secret Manager returned an empty hub token")
    url, revision_before = describe(project, service, region)
    headers = {"authorization": f"Bearer {token}"}
    with httpx.Client(timeout=30, headers=headers) as client:
        created = client.post(f"{url}/plans", json={
            "goal": "redeploy evidence: minimize smoke-job loss with a small safe grid",
            "job_name": "smoke", "timeout_s": 60,
        })
        created.raise_for_status()
        plan = created.json()
        if plan.get("status") != "awaiting-approval":
            raise RuntimeError(f"expected awaiting-approval, got {plan.get('status')}")

        marker = str(int(time.time()))
        gcloud("run", "services", "update", service, "--project", project, "--region", region,
               f"--update-env-vars=MESH_REDEPLOY_MARKER={marker}", "--quiet")
        live_url, revision_after = describe(project, service, region)
        if revision_after == revision_before:
            raise RuntimeError("Cloud Run did not create a replacement revision")

        restored = client.get(f"{live_url}/plans/{plan['thread_id']}")
        restored.raise_for_status()
        restored_plan = restored.json()
        if restored_plan.get("status") != "awaiting-approval":
            raise RuntimeError("replacement instance did not restore the pending approval")

        approved = client.post(f"{live_url}/plans/{plan['thread_id']}/decision", json={"approved": True})
        approved.raise_for_status()
        deadline, finished = time.time() + timeout_s, approved.json()
        while finished.get("status") not in ("completed", "failed", "rejected") and time.time() < deadline:
            time.sleep(2)
            response = client.get(f"{live_url}/plans/{plan['thread_id']}")
            response.raise_for_status()
            finished = response.json()
        if finished.get("status") not in ("completed", "failed", "rejected"):
            raise TimeoutError(f"plan did not finish within {timeout_s}s")

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "project": project, "service": service, "region": region, "service_url": live_url,
        "thread_id": plan["thread_id"], "revision_before": revision_before,
        "revision_after": revision_after, "before_status": plan["status"],
        "restored_status": restored_plan["status"], "final_status": finished.get("status"),
        "plan_source": (plan.get("plan") or {}).get("source"),
        "outcome_status": (finished.get("outcome") or {}).get("status"),
        "report": finished.get("report", ""),
        "assertions": {
            "revision_replaced": revision_after != revision_before,
            "pending_approval_restored": restored_plan["status"] == "awaiting-approval",
            "approval_resumed_to_terminal_state": finished.get("status") in ("completed", "failed", "rejected"),
            "secret_not_recorded": True,
        },
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--service", default="experimentmesh-hub")
    parser.add_argument("--region", default="us-west1")
    parser.add_argument("--secret", default="experimentmesh-hub-token")
    parser.add_argument("--timeout", type=int, default=240)
    parser.add_argument("--output", type=Path, default=Path("evals/results/cloudrun_redeploy.json"))
    args = parser.parse_args(argv)
    evidence = run(args.project, args.service, args.region, args.secret, args.timeout)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
    print(f"redeploy resume passed: {evidence['revision_before']} -> {evidence['revision_after']}")
    print(f"evidence: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
