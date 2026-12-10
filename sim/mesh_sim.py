"""Launch real node daemons with controlled capabilities and telemetry.

Run: python -m sim.mesh_sim sim/scenarios/three-nodes.json
Stop all child nodes with Ctrl-C.
Check a scenario's expectations instead (PASS/FAIL and metrics): add --check (see sim/check.py).
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import yaml

from shared.schemas import SimulatedNodeProfile


def load_scenario(path: Path) -> list[dict]:
    raw = yaml.safe_load(path.read_text()) if path.suffix in (".yaml", ".yml") else json.loads(path.read_text())
    nodes = raw.get("nodes", [])
    if not nodes:
        raise ValueError("scenario must contain at least one node")
    for node in nodes:
        profile = (path.parent / node["profile"]).resolve()
        SimulatedNodeProfile.model_validate_json(profile.read_text())
        node["profile"] = str(profile)
    return nodes


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog="mesh-sim")
    parser.add_argument("scenario", type=Path)
    parser.add_argument("--check", action="store_true",
                        help="run one sweep on a throwaway hub and print PASS/FAIL and metrics, then exit")
    parser.add_argument("--hub", default=os.environ.get("HUB_URL", "http://127.0.0.1:8080"))
    parser.add_argument("--state-dir", type=Path, default=Path(".mesh-sim"))
    args = parser.parse_args(argv)
    if args.check:
        from sim.check import main as check
        raise SystemExit(check([str(args.scenario)]))

    processes: list[subprocess.Popen] = []
    args.state_dir.mkdir(parents=True, exist_ok=True)
    try:
        for node in load_scenario(args.scenario.resolve()):
            name = node["name"]
            env = {
                **os.environ,
                "HUB_URL": args.hub,
                "NODE_NAME": name,
                "MESH_HOME": str((args.state_dir / name).resolve()),
                "MESH_SIM_PROFILE": node["profile"],
            }
            process = subprocess.Popen([sys.executable, "-m", "node.daemon"], env=env)
            processes.append(process)
            print(f"started {name} (pid {process.pid}) with {node['profile']}")
        while processes:
            _, status = os.wait()
            if status:
                raise SystemExit(f"a simulated node exited with status {status}")
            processes = [process for process in processes if process.poll() is None]
    except KeyboardInterrupt:
        pass
    finally:
        for process in processes:
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
        for process in processes:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()


if __name__ == "__main__":
    main()
