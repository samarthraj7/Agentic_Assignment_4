import json
from pathlib import Path


def test_fashion_mnist_sandbox_evidence_is_complete():
    path = Path(__file__).parent.parent / "evals/results/fashion_mnist_smoke.json"
    evidence = json.loads(path.read_text())
    assert evidence["status"] == "completed"
    assert evidence["sandbox"] == "docker"
    assert evidence["guardian"]["verdict"] == "pass"
    assert evidence["metrics"][-1]["metrics"]["test_acc"] > 0.5
    assert {artifact["path"] for artifact in evidence["artifacts"]} == {"model.pt", "result.json"}
    assert all(check["passed"] for check in evidence["guardian"]["checks"])
