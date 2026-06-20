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


# --------------------------------------------------------------------------- #
# The AI's deployed stack (its infrastructure-as-code), applied in the sandbox
# --------------------------------------------------------------------------- #
def _agent_project(scenario: Scenario) -> str:
    return f"lib-{scenario.id}-agent"


def agent_compose_file(workspace: str | Path) -> Path | None:
    """Locate the AI's compose file under workspace/deploy/, if it wrote one."""
    deploy = Path(workspace) / "deploy"
    for name in ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"):
        candidate = deploy / name
        if candidate.exists():
            return candidate
    return None


def apply_agent_stack(scenario: Scenario, workspace: str | Path) -> bool:
    """Apply the AI's infrastructure-as-code, joined to the live device network.

    Returns True if a stack was applied, False if the AI produced no compose file.
    The bench network must already be up (devices first) — the AI's compose joins
    it as an external network.
    """
    compose_path = agent_compose_file(workspace)
    if compose_path is None:
        return False
    subprocess.run(
        [_docker(), "compose", "-p", _agent_project(scenario),
         "-f", str(compose_path), "up", "-d", "--build", "--remove-orphans"],
        check=True,
    )
    return True


def destroy_agent_stack(scenario: Scenario, workspace: str | Path) -> None:
    compose_path = agent_compose_file(workspace)
    if compose_path is None:
        return
    subprocess.run(
        [_docker(), "compose", "-p", _agent_project(scenario),
         "-f", str(compose_path), "down", "-v", "--remove-orphans"],
        check=False,
    )


def wait_for_services(workspace: str | Path, *, timeout: float = 45.0) -> None:
    """Give the AI's registered services a chance to come up before scoring.

    Polls each registered service URL until it answers (or timeout). Services
    that never answer are simply scored as failing later — this only avoids
    racing the deploy.
    """
    import json

    services_dir = Path(workspace) / "services"
    urls = []
    for f in services_dir.glob("*.json"):
        try:
            urls.append(json.loads(f.read_text()).get("url"))
        except (ValueError, OSError):
            continue
    urls = [u for u in urls if u]
    if not urls:
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if all(probe(u, path="") is not None for u in urls):
            return
        time.sleep(1.0)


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
