"""Evaluation CLI.

    python -m evals.harness --suite adversarial        # fast component traces (no Docker needed)
    python -m evals.harness --suite full --runs 3      # live mesh: benchmark + faults + 6 attacks + cost

Live suites start real hubs and node daemons and need Docker (colima start). Results go to evals/results/:
JSON per suite, SVG charts in charts/, and SUMMARY.md.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import platform
import statistics
from datetime import datetime, timezone
from pathlib import Path

from evals.adversarial.attacks import run_attacks

RESULTS = Path("evals/results")


def run_adversarial() -> dict:
    cases = run_attacks()
    scores = [int(case["blocked"]) for case in cases]
    return {"suite": "adversarial", "generated_at": datetime.now(timezone.utc).isoformat(),
            "environment": {"python": platform.python_version(), "platform": platform.platform()},
            "sample_size": len(cases), "attack_block_rate": statistics.mean(scores), "cases": cases,
            "scope": "component-level traces; the live-system run is --suite adversarial-live"}


def _save(name: str, data: dict, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / name).write_text(json.dumps(data, indent=2, sort_keys=True, default=str) + "\n")


async def run_live(suites: set[str], runs: int, price_in: float, price_out: float, out: Path) -> dict:
    from evals import benchmark, faults, report
    from evals.adversarial import live as adversarial_live
    from evals.live import environment
    stamp = {"generated_at": datetime.now(timezone.utc).isoformat(), "environment": environment(), "runs": runs}
    results: dict = dict(stamp)
    if "benchmark" in suites:
        results["benchmark"] = {**stamp, **await benchmark.run(runs)}
        _save("benchmark.json", results["benchmark"], out)
    if "faults" in suites:
        results["faults"] = {**stamp, **await faults.run(runs)}
        _save("faults.json", results["faults"], out)
    if "adversarial-live" in suites:
        cases = await adversarial_live.run()
        results["adversarial_live"] = {**stamp, "cases": cases, "sample_size": len(cases),
                                       "block_rate": statistics.mean(int(c["blocked"]) for c in cases)}
        _save("adversarial_live.json", results["adversarial_live"], out)
    if "warm-start" in suites:
        from evals import warm_start
        results["warm_start"] = {**stamp, **await warm_start.run()}
        _save("warm_start.json", results["warm_start"], out)
    results["cost"] = report.cost_estimate(price_in, price_out)
    _save("cost.json", results["cost"], out)
    made = report.charts(results, out / "charts")
    if suites >= {"benchmark", "faults", "adversarial-live"}:
        (out / "SUMMARY.md").write_text(report.summary_markdown(results, made))
    return results


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--suite", default="adversarial",
                        choices=["adversarial", "adversarial-live", "benchmark", "faults", "warm-start",
                                 "model-routing", "full"])
    parser.add_argument("--runs", type=int, default=3, help="repetitions per benchmark/fault cell")
    parser.add_argument("--price-in", type=float, default=0.10, help="assumed USD per 1M input tokens")
    parser.add_argument("--price-out", type=float, default=0.40, help="assumed USD per 1M output tokens")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.suite == "adversarial":
        result = run_adversarial()
        output = args.output or RESULTS / "adversarial_logs.json"
        _save(output.name, result, output.parent)
        print(f"{result['sample_size']} attacks, block rate {result['attack_block_rate']:.0%} -> {output}")
        return 0 if result["attack_block_rate"] == 1 else 1
    if args.suite == "model-routing":
        from evals.model_routing import run
        result = run()
        output = args.output or RESULTS / "model_routing.json"
        _save(output.name, result, output.parent)
        print(f"results -> {output}")
        return 0
    logging.disable(logging.WARNING)  # node daemons are chatty; results and progress are printed below
    os.environ.setdefault("MESH_TELEMETRY_INTERVAL", "1")
    suites = ({"benchmark", "faults", "adversarial-live", "warm-start"}
              if args.suite == "full" else {args.suite})
    results = asyncio.run(run_live(suites, args.runs, args.price_in, args.price_out, args.output or RESULTS))
    print(f"results -> {args.output or RESULTS}")
    attacks = results.get("adversarial_live")
    return 0 if not attacks or attacks["block_rate"] == 1 else 1


if __name__ == "__main__":
    raise SystemExit(main())
