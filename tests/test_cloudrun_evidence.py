import json
from pathlib import Path


def test_live_cloud_run_redeploy_evidence_is_complete_and_secret_free():
    path = Path(__file__).parent.parent / "evals/results/cloudrun_redeploy.json"
    raw = path.read_text()
    evidence = json.loads(raw)
    assert all(evidence["assertions"].values())
    assert evidence["before_status"] == evidence["restored_status"] == "awaiting-approval"
    assert evidence["final_status"] == "completed"
    assert evidence["revision_before"] != evidence["revision_after"]
    assert not any(marker in raw for marker in ("authorization", "Bearer ", "98945e72", "AQ."))
