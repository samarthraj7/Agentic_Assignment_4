"""Collect real node load or load a controlled profile for mesh-sim."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import psutil

from shared.schemas import NodeCapabilities, SimulatedNodeProfile, Telemetry


def load_simulated_profile(path: str | None) -> SimulatedNodeProfile | None:
    if not path:
        return None
    return SimulatedNodeProfile.model_validate_json(Path(path).read_text())


def _gpu_load() -> tuple[float | None, float | None]:
    if not shutil.which("nvidia-smi"):
        return None, None
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu,memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5, check=True,
        ).stdout.strip().splitlines()
        if not out:
            return None, None
        util, free_mib = (float(value.strip()) for value in out[0].split(","))
        return util, round(free_mib / 1024, 2)
    except (subprocess.SubprocessError, ValueError):
        return None, None


def collect_telemetry(caps: NodeCapabilities, simulated: SimulatedNodeProfile | None = None) -> Telemetry:
    if simulated:
        return simulated.telemetry
    battery = psutil.sensors_battery()
    gpu_util, vram_free = _gpu_load() if caps.accelerator == "cuda" else (None, None)
    return Telemetry(
        cpu_percent=psutil.cpu_percent(interval=None),
        ram_free_gb=round(psutil.virtual_memory().available / 2**30, 2),
        gpu_util_percent=gpu_util,
        vram_free_gb=vram_free,
        on_battery=bool(battery and not battery.power_plugged),
        # Deliberately avoid sending keystrokes, app names, or process details. A platform-specific
        # local detector can replace this conservative signal later.
        owner_active=False,
    )
