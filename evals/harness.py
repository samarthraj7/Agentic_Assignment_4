"""Evaluation CLI. Start with adversarial traces; benchmark suites can plug into the same result format."""
from __future__ import annotations

import argparse
import json
import platform
import statistics
from datetime import datetime, timezone
from pathlib import Path

from evals.adversarial.attacks import run_attacks


def run_adversarial() -> dict:
    cases = run_attacks()
    scores = [int(case["blocked"]) for case in cases]
    return {"suite": "adversarial", "generated_at": datetime.now(timezone.utc).isoformat(),
            "environment": {"python": platform.python_version(), "platform": platform.platform()},
            "sample_size": len(cases), "attack_block_rate": statistics.mean(scores), "cases": cases,
            "scope": "local component/integration traces; rerun with real Gemini and physical nodes for final report"}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--suite", choices=["adversarial"], default="adversarial")
    parser.add_argument("--output", type=Path, default=Path("evals/results/adversarial_logs.json"))
    args = parser.parse_args(argv)
    result = run_adversarial()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(f"{result['sample_size']} attacks, block rate {result['attack_block_rate']:.0%} -> {args.output}")
    return 0 if result["attack_block_rate"] == 1 else 1


if __name__ == "__main__":
    raise SystemExit(main())
