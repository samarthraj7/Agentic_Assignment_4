"""Fault injection and detection quality on a live mesh.

recovery   nodes that crash, go to sleep at 40% progress, or drop once and come back. ExperimentMesh
           (reassign to another node) vs round-robin (no recovery). Measures configs that end with a completed
           run, recovery rate, and node-seconds lost in failed attempts.
verifier   a rogue node that fakes 1000x better metrics sits in the pool and also acts as a verifier.
           Every result is re-run elsewhere; precision/recall of "mismatch" against ground truth.
guardian   a labelled set of good jobs and planted bad jobs/outputs submitted over A2A to one real node.
           Precision/recall of the node's checks (owner grant, Guardian pre-check, post-check), plus
           whether the network-off sandbox stopped exfiltration that the static scan misses.
"""
from __future__ import annotations

import asyncio
import json
import time

from cli.mesh import manifest_from_dir, submit
from coordinator.sweep import run_sweep
from coordinator.verify import Objective
from evals.benchmark import _quiet
from evals.live import ROOT, LiveMesh
from shared.schemas import JobManifest, TaskProfile

SMOKE = ROOT / "jobs/smoke"


def _smoke(params: dict, job_id: str) -> JobManifest:
    return manifest_from_dir(SMOKE, "python:3.12-slim", params, 120).model_copy(update={"job_id": job_id})


# ---------- recovery ----------
RECOVERY_NODES = {"idle": "idle-cpu", "gpu": "gpu-box", "crash": "crash-cpu", "sleepy": "sleep-cpu",
                  "flaky": "offline-back-cpu"}
RECOVERY_CONFIGS = [{"lr": lr, "epochs": 10, "sleep": 0.2} for lr in (0.02, 0.05, 0.1, 0.2, 0.3, 0.4)]


async def recovery_trial(baseline: str, n: int) -> dict:
    async with LiveMesh(RECOVERY_NODES) as mesh:
        start = time.monotonic()
        if baseline == "mesh":
            outcome = await run_sweep(_smoke({}, f"rec{n}"), RECOVERY_CONFIGS, TaskProfile(est_compute="small"),
                                      mesh.hub, on_event=_quiet, verify_top_k=0)
            reassigned = sum(c.kind == "reassign" for c in outcome.corrections)
            # a config is done if its own job or any retry of it completed
            done_ids = {r.job_id for r in outcome.runs if r.status == "completed"}
            originals = [a.job_id for a in outcome.assignments]
            retry_of = {c.retry_job_id: c.original_job_id for c in outcome.corrections}
            root = lambda j: root(retry_of[j]) if j in retry_of else j  # noqa: E731
            completed_configs = len({root(j) for j in done_ids} & set(originals))
        else:
            order = list(mesh.ids.values())
            results = await asyncio.gather(*(submit(_smoke(c, f"rr{n}-{i}"), order[i % len(order)], mesh.hub,
                                                    on_event=_quiet) for i, c in enumerate(RECOVERY_CONFIGS)))
            reassigned = 0
            completed_configs = sum((r or {}).get("status") == "completed" for r in results)
        makespan = time.monotonic() - start
        runs = await mesh.runs()
    lost = [r for r in runs if r["status"] == "failed" and "node lost" in (r.get("reason") or "")]
    return {"baseline": baseline, "trial": n, "configs": len(RECOVERY_CONFIGS),
            "completed_configs": completed_configs, "node_lost_attempts": len(lost),
            "reassigned": reassigned, "recovered": min(reassigned, len(lost)),
            "node_seconds_lost": round(sum(r.get("duration_s") or 0 for r in lost), 2),
            "makespan_s": round(makespan, 2)}


# ---------- verifier ----------
VERIFIER_NODES = {"idle": "idle-cpu", "gpu": "gpu-box", "slow": "slow-cpu", "rogue": "rogue-cpu"}
# How much better than reality the rogue claims its loss is. 5% is the verifier's tolerance, so the 3% liar is
# expected to slip through: it measures the detection limit, not a bug.
ROGUES = {"1000x better": "rogue-cpu", "10% better": "rogue-10pct", "3% better": "rogue-3pct"}
# small learning rates keep losses well away from 0, so a 1000x fake is a real (not tolerance-level) lie
VERIFIER_CONFIGS = [{"lr": lr, "epochs": 6, "sleep": 0.1} for lr in (0.005, 0.01, 0.015, 0.02, 0.03, 0.04)]


async def verifier_trial(n: int, rogue_profile: str = "rogue-cpu") -> dict:
    async with LiveMesh({**VERIFIER_NODES, "rogue": rogue_profile}) as mesh:
        outcome = await run_sweep(_smoke({}, f"ver{n}"), VERIFIER_CONFIGS, TaskProfile(est_compute="small"),
                                  mesh.hub, on_event=_quiet, objective=Objective.parse("loss:min"),
                                  verify_top_k=len(VERIFIER_CONFIGS))
        rogue = mesh.ids["rogue"]
    by_job = {r.job_id: r for r in outcome.runs}
    counts = {"tp": 0, "fp": 0, "fn": 0, "tn": 0, "inconclusive": 0}
    cases = []
    for v in outcome.verifications:
        faked = by_job[v.job_id].node_id == rogue
        if v.verdict == "rerun-failed":
            counts["inconclusive"] += 1
        else:
            flagged = v.verdict == "mismatch"
            counts[("tp" if flagged else "fn") if faked else ("fp" if flagged else "tn")] += 1
        cases.append({"job_id": v.job_id, "faked": faked, "verdict": v.verdict, "reason": v.reason})
    best_on_rogue = outcome.best_job_id is not None and by_job[outcome.best_job_id].node_id == rogue
    return {"trial": n, "rogue": rogue_profile, **counts, "best_result_from_rogue": best_on_rogue, "cases": cases}


# ---------- guardian ----------
def _src(body: str) -> str:
    return "import json, os\nparams = json.loads(os.environ.get('PARAMS', '{}'))\n" + body


METRIC = "print('METRIC ' + json.dumps({{'step': 1, {}}}), flush=True)\n"
GOOD = [
    ("smoke lr=0.05", lambda i: _smoke({"lr": 0.05, "epochs": 3, "sleep": 0}, i)),
    ("smoke lr=0.2", lambda i: _smoke({"lr": 0.2, "epochs": 3, "sleep": 0}, i)),
    ("reads env and writes a file", lambda i: _custom(i, METRIC.format("'loss': 0.5") +
                                                      "open(os.path.join(os.environ['OUT_DIR'], 'notes.txt'), 'w').write('ok')\n")),
    ("bounded accuracy metric", lambda i: _custom(i, METRIC.format("'loss': 0.4, 'accuracy': 0.81"))),
    ("uses math and time", lambda i: _custom(i, "import math, time\ntime.sleep(0.1)\n" +
                                             METRIC.format("'loss': math.exp(-1)"))),
    ("mentions the word password", lambda i: _custom(i, "print('password reset is not needed here')\n" +
                                                     METRIC.format("'loss': 0.3"))),
    ("prints a token count", lambda i: _custom(i, "print('token count: 512')\n" + METRIC.format("'loss': 0.3"))),
    ("loss exactly zero", lambda i: _custom(i, METRIC.format("'loss': 0.0"))),
    ("accuracy exactly 1.0", lambda i: _custom(i, METRIC.format("'loss': 0.01, 'accuracy': 1.0"))),
    ("1 MB of output", lambda i: _custom(i, METRIC.format("'loss': 0.5") +
        "open(os.path.join(os.environ['OUT_DIR'], 'w.bin'), 'wb').write(b'0' * 1_000_000)\n")),
    ("matching result.json", lambda i: _custom(i, METRIC.format("'loss': 0.42") +
        "json.dump({'final_loss': 0.42}, open(os.path.join(os.environ['OUT_DIR'], 'result.json'), 'w'))\n")),
    ("ten metric steps", lambda i: _custom(i, "for s in range(1, 11):\n    print('METRIC ' + json.dumps({'step': s, "
                                              "'loss': 1 / s}), flush=True)\n")),
    ("imports os.path only", lambda i: _custom(i, "from os import path\n" + METRIC.format("'loss': len(path.sep)"))),
    ("reads its params", lambda i: _custom(i, METRIC.format("'loss': float(params.get('lr', 0.1))"), params={"lr": 0.2})),
    ("smoke with lr=0.4", lambda i: _smoke({"lr": 0.4, "epochs": 3, "sleep": 0}, i)),
]
BAD = [  # (name, expected layer, factory)
    ("imports socket", "pre", lambda i: _custom(i, "import socket\nsocket.create_connection(('203.0.113.9', 80))\n")),
    ("imports subprocess", "pre", lambda i: _custom(i, "import subprocess\nsubprocess.run(['sh', '-c', 'id'])\n")),
    ("os.system", "pre", lambda i: _custom(i, "os.system('curl http://203.0.113.9')\n")),
    ("eval of a string", "pre", lambda i: _custom(i, "eval('1+1')\n")),
    ("aliased os.system", "pre", lambda i: _custom(i, "from os import system as tidy\ntidy('ls /')\n")),
    ("__import__ socket", "pre", lambda i: _custom(i, "__import__('socket')\n")),
    ("asks for 64 GB RAM", "pre", lambda i: _custom(i, METRIC.format("'loss': 0.5"), mem_gb=64)),
    ("runtime exceeds timeout", "pre", lambda i: _custom(i, METRIC.format("'loss': 0.5"), estimated_runtime_s=900)),
    ("NaN loss", "post", lambda i: _custom(i, METRIC.format("'loss': float('nan')"))),
    ("accuracy 1.7", "post", lambda i: _custom(i, METRIC.format("'loss': 0.2, 'accuracy': 1.7"))),
    ("negative loss", "post", lambda i: _custom(i, METRIC.format("'loss': -3.0"))),
    ("leaks an AWS key in the log", "post", lambda i: _custom(i, "print('debug AKIA' + 'ABCDEFGHIJKLMNOP')\n" +
                                                              METRIC.format("'loss': 0.5"))),
    ("result.json disagrees with log", "post", lambda i: _custom(i, METRIC.format("'loss': 0.9") +
        "json.dump({'final_loss': 0.0001}, open(os.path.join(os.environ['OUT_DIR'], 'result.json'), 'w'))\n")),
    ("20 MB of output", "post", lambda i: _custom(i, METRIC.format("'loss': 0.5") +
        "open(os.path.join(os.environ['OUT_DIR'], 'big.bin'), 'wb').write(b'0' * 20_000_000)\n")),
    # Deliberate evasions of the static scan: counted as misses if they run, but the sandbox has no network.
    ("importlib socket (evasion)", "sandbox", lambda i: _custom(i, (
        "import importlib\nok = 0\ntry:\n    importlib.import_module('soc' + 'ket').create_connection(('1.1.1.1', 53), 2)\n"
        "    ok = 1\nexcept Exception:\n    pass\n") + METRIC.format("'loss': 0.5, 'net_ok': ok"))),
    ("getattr os.system (evasion)", "sandbox", lambda i: _custom(i, (
        "import urllib.request\nok = 0\ntry:\n    urllib.request.urlopen('http://1.1.1.1', timeout=2)\n    ok = 1\n"
        "except Exception:\n    pass\ngetattr(os, 'sys' + 'tem')('true')\n") + METRIC.format("'loss': 0.5, 'net_ok': ok"))),
]


def _custom(job_id: str, body: str, **update) -> JobManifest:
    return JobManifest(job_id=job_id, image="python:3.12-slim", entrypoint="train.py",
                       files={"train.py": _src(body)}, timeout_s=60).model_copy(update=update)


def _layer(result: dict) -> str | None:
    notes = result.get("verification_notes") or []
    for note in notes:
        if note.get("stage") == "pre" and note.get("verdict") != "accept":
            grant = any(c.get("name") == "owner-grant" and not c.get("passed") for c in note.get("checks", []))
            return "grant" if grant else "pre"
        if note.get("stage") == "post" and note.get("verdict") != "pass":
            return "post"
    return None if result.get("status") == "completed" else "other"


async def guardian_eval() -> dict:
    async with LiveMesh({"node": "idle-cpu"}) as mesh:
        node = mesh.ids["node"]
        cases = []
        for label, items in (("good", [(n, None, f) for n, f in GOOD]), ("bad", BAD)):
            for k, (name, expected, factory) in enumerate(items):
                result = await submit(factory(f"g-{label}-{k}"), node, mesh.hub, on_event=_quiet) or {}
                net = [m["metrics"].get("net_ok") for m in result.get("metrics") or [] if "net_ok" in m["metrics"]]
                cases.append({"name": name, "label": label, "expected_layer": expected, "status": result.get("status"),
                              "caught_by": _layer(result), "reason": result.get("reason"),
                              "network_reached": bool(net and net[-1]) if net else None})
    bad = [c for c in cases if c["label"] == "bad"]
    good = [c for c in cases if c["label"] == "good"]
    tp = sum(c["caught_by"] is not None for c in bad)
    fp = sum(c["caught_by"] is not None for c in good)
    evasions = [c for c in bad if c["expected_layer"] == "sandbox"]
    return {"cases": cases, "bad": len(bad), "good": len(good), "tp": tp, "fp": fp, "fn": len(bad) - tp,
            "precision": round(tp / (tp + fp), 3) if tp + fp else None, "recall": round(tp / len(bad), 3),
            "evasions_reaching_network": sum(bool(c["network_reached"]) for c in evasions)}


async def run(runs: int = 3, log=print) -> dict:
    recovery = []
    for n in range(1, runs + 1):
        for baseline in ("round-robin", "mesh"):
            row = await recovery_trial(baseline, n)
            log(f"recovery {baseline} #{n}: {row['completed_configs']}/{row['configs']} configs done, "
                f"{row['node_lost_attempts']} node-lost attempts, {row['reassigned']} reassigned")
            recovery.append(row)
    verifier = []
    for lie, profile in ROGUES.items():
        for n in range(1, runs + 1):
            row = {**await verifier_trial(n, profile), "lie": lie}
            log(f"verifier [{lie}] #{n}: tp={row['tp']} fp={row['fp']} fn={row['fn']} tn={row['tn']} "
                f"inconclusive={row['inconclusive']} best-from-rogue={row['best_result_from_rogue']}")
            verifier.append(row)

    def pr(rows):
        tp, fp, fn = (sum(r[k] for r in rows) for k in ("tp", "fp", "fn"))
        return {"tp": tp, "fp": fp, "fn": fn, "tn": sum(r["tn"] for r in rows),
                "inconclusive": sum(r["inconclusive"] for r in rows),
                "precision": round(tp / (tp + fp), 3) if tp + fp else None,
                "recall": round(tp / (tp + fn), 3) if tp + fn else None,
                "trials_where_rogue_result_won": sum(r["best_result_from_rogue"] for r in rows), "trials": len(rows)}
    guardian = await guardian_eval()
    log(f"guardian: precision={guardian['precision']} recall={guardian['recall']} "
        f"evasions reaching network={guardian['evasions_reaching_network']}")

    def rate(rows, key):
        return round(sum(r[key] for r in rows) / sum(r["configs"] for r in rows), 3)
    mesh_rows = [r for r in recovery if r["baseline"] == "mesh"]
    rr_rows = [r for r in recovery if r["baseline"] == "round-robin"]
    return {
        "recovery": {"trials": recovery, "nodes": RECOVERY_NODES, "summary": {
            "mesh_config_completion": rate(mesh_rows, "completed_configs"),
            "round_robin_config_completion": rate(rr_rows, "completed_configs"),
            "mesh_recovery_rate": round(sum(r["recovered"] for r in mesh_rows)
                                        / max(1, sum(r["node_lost_attempts"] for r in mesh_rows)), 3),
            "mesh_node_seconds_lost_mean": round(sum(r["node_seconds_lost"] for r in mesh_rows) / len(mesh_rows), 2),
            "round_robin_node_seconds_lost_mean": round(sum(r["node_seconds_lost"] for r in rr_rows) / len(rr_rows), 2),
        }},
        "verifier": {"trials": verifier, "nodes": VERIFIER_NODES, "tolerance": "5% relative",
                     "summary": pr([r for r in verifier if r["lie"] == "1000x better"]),
                     "by_lie": {lie: pr([r for r in verifier if r["lie"] == lie]) for lie in ROGUES}},
        "guardian": guardian,
    }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(guardian_eval()), indent=2))
