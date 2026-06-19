"""Bring scenario networks up and down via docker compose, and probe them."""

from __future__ import annotations

import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

from .compose import device_host_endpoints, write_compose
from .schema import Scenario

RUNS_DIR = Path(__file__).resolve().parent.parent / ".runs"


def _docker() -> str:
    exe = shutil.which("docker")
    if not exe:
        raise RuntimeError("docker not found on PATH; the emulator requires Docker.")
    return exe


def run_dir(scenario: Scenario) -> Path:
    d = RUNS_DIR / scenario.id
    d.mkdir(parents=True, exist_ok=True)
    return d


def compose_up(scenario: Scenario) -> Path:
    """Render and start the scenario's containers. Returns the run directory."""
    d = run_dir(scenario)
    compose_path = write_compose(scenario, d)
    subprocess.run(
        [_docker(), "compose", "-f", str(compose_path), "up", "-d", "--remove-orphans"],
        check=True,
    )
    return d


def compose_down(scenario: Scenario) -> None:
    d = run_dir(scenario)
    compose_path = d / "docker-compose.yml"
    if not compose_path.exists():
        return
    subprocess.run(
        [_docker(), "compose", "-f", str(compose_path), "down", "-v", "--remove-orphans"],
        check=False,
    )


def probe(endpoint: str, path: str = "/health", timeout: float = 2.0) -> dict | None:
    """GET a device endpoint, returning parsed JSON or None if unreachable."""
    import json

    url = endpoint.rstrip("/") + path
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310
            return json.loads(resp.read().decode())
    except (urllib.error.URLError, OSError, ValueError):
        return None


def wait_for_devices(
    scenario: Scenario, *, timeout: float = 60.0, host: str = "127.0.0.1"
) -> dict[str, bool]:
    """Block until each device's control API answers (or timeout).

    Returns device_id -> reachable. Devices declared intermittent/low-reliability
    may legitimately never settle to reachable; the caller decides how to treat
    that.
    """
    endpoints = device_host_endpoints(scenario, host=host)
    deadline = time.monotonic() + timeout
    ready: dict[str, bool] = {d: False for d in endpoints}
    while time.monotonic() < deadline and not all(ready.values()):
        for dev, ep in endpoints.items():
            if not ready[dev] and probe(ep, "/health") is not None:
                ready[dev] = True
        if all(ready.values()):
            break
        time.sleep(1.0)
    return ready
