import json

from cli.doctor import exit_code, run_checks
from shared.schemas import GpuInfo, NodeCapabilities


class Response:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def raise_for_status(self):
        if self.status_code >= 400:
            import httpx
            raise httpx.HTTPStatusError("bad", request=None, response=None)

    def json(self):
        return self.payload


def test_doctor_checks_ready_physical_node(tmp_path, monkeypatch):
    (tmp_path / "grant.json").write_text(json.dumps({
        "owner": "rhesha", "allowed_images": ["python:3.12-slim"], "max_job_seconds": 600,
        "max_cpus": 2, "max_mem_gb": 4, "max_jobs_per_day": 20,
    }))
    monkeypatch.setenv("MESH_OLLAMA_ENABLED", "1")
    monkeypatch.setenv("MESH_OLLAMA_MODEL", "gemma4:e2b")

    def get(url, timeout):
        if url.endswith("/health"):
            return Response({"status": "ok", "server_time": 1000, "ledger": "SqliteLedger"})
        return Response({"models": [{"name": "gemma4:e2b"}]})

    caps = NodeCapabilities(platform="test", cpu_count=8, ram_gb=16, accelerator="cuda",
                            gpus=[GpuInfo(name="Test GPU", vram_gb=8)], docker=True)
    checks = run_checks("http://hub", tmp_path, get=get, docker_probe=lambda: True,
                        capabilities_probe=lambda: caps, now=lambda: 1002)
    assert exit_code(checks) == 0
    assert {check.name: check.status for check in checks} == {
        "docker": "pass", "hub": "pass", "clock": "pass", "grant": "pass",
        "gpu": "pass", "ollama": "pass",
    }


def test_doctor_fails_actionably_for_docker_clock_and_bad_grant(tmp_path, monkeypatch):
    (tmp_path / "grant.json").write_text("not json")
    monkeypatch.delenv("MESH_OLLAMA_ENABLED", raising=False)
    monkeypatch.delenv("MESH_OLLAMA_URL", raising=False)
    monkeypatch.delenv("MESH_OLLAMA_MODEL", raising=False)
    caps = NodeCapabilities(platform="test", cpu_count=4, ram_gb=8, docker=False)
    checks = run_checks("http://hub", tmp_path,
                        get=lambda *_args, **_kwargs: Response({"server_time": 1, "ledger": "x"}),
                        docker_probe=lambda: False, capabilities_probe=lambda: caps, now=lambda: 100)
    by_name = {check.name: check for check in checks}
    assert exit_code(checks) == 1
    assert by_name["docker"].status == "fail" and "Docker Desktop" in by_name["docker"].detail
    assert by_name["clock"].status == "fail" and by_name["grant"].status == "fail"
    assert by_name["gpu"].status == "warn" and by_name["ollama"].status == "warn"
