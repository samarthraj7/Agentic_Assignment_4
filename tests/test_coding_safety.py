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


def test_guardian_accepts_allowed_files_inside_a_new_folder_and_names_the_extra_ones(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    # First live run: the files the task allowed lived in a new src/ folder, git reported only "src/",
    # and the Guardian rejected correct work.
    import subprocess
    from node.daemon import load_grant
    from node.guardian.code_check import check_coding_diff
    from shared.schemas import CodingTask
    git = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)  # noqa: E731
    git("init", "-q")
    (repo / "README.md").write_text("x\n")
    git("add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "init")
    (repo / "src").mkdir()
    (repo / "src" / "game.js").write_text("export const board = [];\n")
    (repo / "src" / "game.test.js").write_text("test('x', () => {});\n")
    task = CodingTask.model_validate({
        "task_id": "t-0", "plan_id": "p", "repo": "o/r", "title": "logic", "instructions": "x",
        "acceptance_command": ["npm", "test"], "agent": "claude-code", "task_index": 0, "total_tasks": 2,
        "base_branch": "main", "run_branch": "mesh/p", "allowed_files": ["src/game.js", "src/game.test.js"]})
    grant = load_grant(tmp_path / "home", "owner").model_copy(update={
        "coding": True, "coding_agents": ["claude-code"], "allowed_repos": ["o/r"]})
    ok = check_coding_diff(task, "n", repo, grant)
    assert ok.verdict != "fail", [c.detail for c in ok.checks if not c.passed]
    (repo / "checkers.py").write_text("print('leftover')\n")
    bad = check_coding_diff(task, "n", repo, grant)
    files = next(c for c in bad.checks if c.name == "allowed-files")
    assert bad.verdict == "fail" and "checkers.py" in files.detail and "src/" not in files.detail.replace("src/game", "")
