from pathlib import Path
import os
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


def test_redeploy_only_builds_head_and_updates_the_existing_image(tmp_path):
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    log = tmp_path / "gcloud.log"
    gcloud = fake_bin / "gcloud"
    gcloud.write_text(
        "#!/usr/bin/env bash\n"
        "printf '%s\\n' \"$*\" >> \"$GCLOUD_LOG\"\n"
        "if [[ \"$*\" == *\"--format=value(status.url)\"* ]]; then\n"
        "  printf '%s\\n' 'https://existing.example'\n"
        "fi\n"
    )
    gcloud.chmod(0o755)
    docker = fake_bin / "docker"
    docker.write_text("#!/usr/bin/env bash\nexit 0\n")
    docker.chmod(0o755)
    env = os.environ | {
        "PATH": f"{fake_bin}:{os.environ['PATH']}",
        "GCLOUD_LOG": str(log),
        "PROJECT_ID": "test-project",
        "MESH_ALLOW_DIRTY_DEPLOY": "1",  # the test runs in a working tree that may have edits
    }

    completed = subprocess.run(
        ["bash", str(ROOT / "deploy/cloudrun.sh"), "--redeploy"],
        cwd=ROOT,
        env=env,
        check=True,
        text=True,
        capture_output=True,
    )
    calls = log.read_text()
    assert "builds submit --project test-project --config deploy/cloudbuild.yaml" in calls
    assert "run services update experimentmesh-hub" in calls
    assert "--image us-west1-docker.pkg.dev/test-project/experimentmesh/hub:" in calls
    assert "redeployed: https://existing.example" in completed.stdout
    for forbidden in (
        "services enable",
        "firestore databases create",
        "iam service-accounts create",
        "secrets versions add",
        "secrets create",
        "run deploy",
        "--set-env-vars",
        "--set-secrets",
        "--service-account",
    ):
        assert forbidden not in calls


def test_redeploy_refuses_uncommitted_image_files(tmp_path):
    repo = tmp_path / "repo"
    (repo / "deploy").mkdir(parents=True)
    (repo / "hub").mkdir()
    (repo / "deploy/cloudrun.sh").write_text((ROOT / "deploy/cloudrun.sh").read_text())
    (repo / "hub/app.py").write_text("x = 1\n")
    git = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)  # noqa: E731
    git("init", "-q")
    git("-c", "user.email=t@example.com", "-c", "user.name=t", "add", ".")
    git("-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-qm", "init")
    (repo / "hub/app.py").write_text("x = 2\n")  # edited but not committed
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    for tool in ("gcloud", "docker"):
        (fake_bin / tool).write_text("#!/usr/bin/env bash\nexit 0\n")
        (fake_bin / tool).chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k != "MESH_ALLOW_DIRTY_DEPLOY"} | {
        "PATH": f"{fake_bin}:{os.environ['PATH']}", "PROJECT_ID": "test-project"}
    completed = subprocess.run(["bash", "deploy/cloudrun.sh", "--redeploy"], cwd=repo, env=env,
                               text=True, capture_output=True)
    assert completed.returncode != 0 and "uncommitted changes" in completed.stderr
