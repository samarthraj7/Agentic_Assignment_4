from pathlib import Path
import subprocess

ROOT = Path(__file__).parent.parent


def test_cloud_run_script_is_valid_and_enforces_durable_safe_topology():
    script = ROOT / "deploy/cloudrun.sh"
    subprocess.run(["bash", "-n", str(script)], check=True)
    text = script.read_text()
    for required in [
        "MESH_LEDGER=firestore", "MESH_GRAPH_CHECKPOINTER=firestore", "--max-instances=1",
        "--set-secrets", "roles/datastore.user", "roles/secretmanager.secretAccessor",
        "--allow-unauthenticated", "--preflight",
    ]:
        assert required in text
    assert "printf '%s' \"$MESH_HUB_TOKEN\"" in text
    assert "printf '%s' \"$GEMINI_API_KEY\"" in text
    cloudbuild = (ROOT / "deploy/cloudbuild.yaml").read_text()
    assert "deploy/Dockerfile.hub" in cloudbuild and "${_IMAGE}" in cloudbuild


def test_hub_container_contains_every_runtime_package():
    dockerfile = (ROOT / "deploy/Dockerfile.hub").read_text()
    assert all(f"COPY {package} {package}" in dockerfile
               for package in ("shared", "hub", "coordinator", "cli", "jobs"))
