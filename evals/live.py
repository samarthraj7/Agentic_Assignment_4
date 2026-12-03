"""A real, throwaway mesh for evaluations: a hub (uvicorn + SQLite) and real node daemons with simulated
hardware profiles, all talking A2A through the hub and running jobs in the Docker sandbox.

Every evaluation that claims to test "the running system" goes through this, not through unit-level calls.
"""
from __future__ import annotations

import asyncio
import json
import os
import platform
import socket
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

import httpx
import uvicorn

from hub.app import create_app
from hub.ledger import SqliteLedger
from node.daemon import NodeDaemon
from node.executor import sandbox

ROOT = Path(__file__).parents[1]
PROFILES = ROOT / "sim" / "profiles"


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def environment() -> dict:
    info = {"platform": platform.platform(), "machine": platform.machine(), "python": platform.python_version(),
            "sandbox": "docker" if sandbox.docker_available() else "UNSANDBOXED (dev fallback)"}
    try:
        import docker
        d = docker.from_env().info()
        info["docker"] = {"cpus": d.get("NCPU"), "mem_gb": round(d.get("MemTotal", 0) / 2**30, 1),
                          "server": d.get("ServerVersion"), "os": d.get("OperatingSystem")}
    except Exception as exc:  # noqa: BLE001 - recorded, not fatal
        info["docker"] = f"unavailable: {type(exc).__name__}"
    return info


class LiveMesh:
    """`async with LiveMesh({"idle": "idle-cpu", ...}) as mesh:` → mesh.hub, mesh.ids["idle"]."""

    def __init__(self, nodes: dict[str, str], web_planner: Callable | None = None, grant: dict | None = None):
        self.spec, self.web_planner, self.grant = nodes, web_planner, grant
        self.tmp = Path(tempfile.mkdtemp(prefix="mesh-eval-"))
        self.ids: dict[str, str] = {}
        self.daemons: dict[str, NodeDaemon] = {}

    async def __aenter__(self) -> "LiveMesh":
        if not sandbox.docker_available():
            raise RuntimeError("evaluations need Docker (colima start); refusing to measure an unsandboxed mesh")
        os.environ.setdefault("MESH_TELEMETRY_INTERVAL", "1")
        port = _port()
        self.hub = f"http://127.0.0.1:{port}"
        self.ledger = SqliteLedger(str(self.tmp / "hub.db"))
        planner = self.web_planner(self.ledger, self.hub) if self.web_planner else None
        self.server = uvicorn.Server(uvicorn.Config(create_app(self.ledger, web_planner=planner), port=port,
                                                    log_level="warning"))
        threading.Thread(target=self.server.run, daemon=True).start()
        while not self.server.started:
            await asyncio.sleep(0.05)
        self.tasks = []
        for name, profile in self.spec.items():
            home = self.tmp / name
            home.mkdir()
            if self.grant:
                (home / "grant.json").write_text(json.dumps({**self.grant, "owner": name}))
            os.environ["MESH_SIM_PROFILE"] = str(PROFILES / f"{profile}.json")
            try:
                daemon = NodeDaemon(self.hub, name, home)
            finally:
                os.environ.pop("MESH_SIM_PROFILE", None)
            self.daemons[name], self.ids[name] = daemon, daemon.node_id
            self.tasks.append(asyncio.create_task(daemon.run()))
        await self.wait_online()
        return self

    async def wait_online(self, timeout: float = 30) -> None:
        deadline = time.time() + timeout
        async with httpx.AsyncClient() as h:
            while time.time() < deadline:
                nodes = {n["node_id"]: n for n in (await h.get(f"{self.hub}/nodes")).json()}
                if all(nodes.get(i, {}).get("online") and nodes[i].get("telemetry") for i in self.ids.values()):
                    return
                await asyncio.sleep(0.2)
        raise TimeoutError("simulated nodes did not come online")

    async def nodes(self) -> list[dict]:
        async with httpx.AsyncClient() as h:
            return (await h.get(f"{self.hub}/nodes")).json()

    async def runs(self) -> list[dict]:
        async with httpx.AsyncClient() as h:
            return (await h.get(f"{self.hub}/runs", params={"limit": 1000})).json()

    def name_of(self, node_id: str | None) -> str | None:
        return next((n for n, i in self.ids.items() if i == node_id), node_id)

    async def __aexit__(self, *exc) -> None:
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.server.should_exit = True
