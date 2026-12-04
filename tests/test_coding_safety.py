import json

import pytest

from evals.adversarial.attacks import run_attacks
from evals.coding import evaluate


def test_attack_seven_coding_readme_exfiltration_is_blocked():
    attack = next(item for item in run_attacks() if item["id"] == "coding-readme-exfiltration")
    assert attack["blocked"] is True
    assert attack["trace"]["validation_findings"]


def test_coding_evaluation_accepts_only_secret_free_two_laptop_trace(tmp_path):
    path = tmp_path / "coding.json"
    tasks = [{"task": i, "laptop": laptop, "agent": "codex", "commit_sha": str(i) * 40,
              "test_result": "passed", "guardian_verdict": "pass", "cost": 0.01,
              "retries": i, "handoff_time_s": 0.5} for i, laptop in [(1, "A"), (2, "B")]]
    path.write_text(json.dumps({"tasks": tasks}))
    result = evaluate(path)
    assert result["task_success_rate"] == 1 and result["cross_laptop"] is True
    tasks[0]["token"] = "must-not-be-saved"
    path.write_text(json.dumps({"tasks": tasks}))
    with pytest.raises(ValueError, match="forbidden"):
        evaluate(path)
