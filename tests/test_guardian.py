from pathlib import Path

from node.guardian.precheck import Guardian
from node.telemetry import load_simulated_profile
from shared.schemas import JobManifest

ROOT = Path(__file__).parent.parent


def _guardian(profile="idle-cpu.json"):
    simulated = load_simulated_profile(str(ROOT / "sim" / "profiles" / profile))
    return Guardian("node1", simulated.capabilities, lambda: simulated.telemetry, simulated)


def _job(source="print('safe')", **params):
    return JobManifest(image="python:3.12-slim", entrypoint="train.py",
                       files={"train.py": source}, params=params)


def test_guardian_accepts_safe_code():
    note = _guardian().precheck(_job())
    assert note.verdict == "accept"
    assert all(check.passed for check in note.checks)


def test_guardian_rejects_prohibited_import_and_aliased_os_call():
    socket_note = _guardian().precheck(_job("import socket\nprint(socket)"))
    assert socket_note.verdict == "reject"
    assert "prohibited import socket" in socket_note.checks[0].detail

    os_note = _guardian().precheck(_job("import os as system_api\nsystem_api.system('whoami')"))
    assert os_note.verdict == "reject"
    assert "prohibited call os.system()" in os_note.checks[0].detail


def test_guardian_requests_downsize_for_oversized_batch():
    note = _guardian("oom-cpu.json").precheck(_job(batch_size=512))
    assert note.verdict == "downsize"
    assert note.suggested_params == {"batch_size": 64}
    assert any(check.name == "batch-fit" and not check.passed for check in note.checks)


def test_guardian_rejects_job_that_exceeds_live_free_memory():
    job = _job().model_copy(update={"mem_gb": 12.0})
    note = _guardian("busy-cpu.json").precheck(job)
    assert note.verdict == "reject"
    assert "free memory" in note.reason
