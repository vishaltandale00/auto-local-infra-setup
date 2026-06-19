"""Render a scenario into a runnable docker-compose project.

Each device becomes a container running the `localinfra/device` simulator,
parameterized by a JSON device profile. IoT-style devices share an MQTT broker.
Every device joins one bench network and publishes its control API on a unique
host port so the harness (and the AI under test) can reach it.
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from .schema import Capability, Device, Scenario

BASE_HOST_PORT = 18000  # device control ports are mapped to 18000 + index


def _device_environment(scenario: Scenario, device: Device, needs_mqtt: bool) -> dict[str, str]:
    env = {
        "DEVICE_PROFILE": json.dumps(
            {
                "id": device.id,
                "name": device.name,
                "type": device.type.value,
                "os": device.os,
                "capabilities": [c.value for c in device.capabilities],
                "resources": device.resources.model_dump(),
                "connectivity": device.connectivity.model_dump(mode="json"),
                "exposes": [s.model_dump() for s in device.exposes],
                "tags": device.tags,
            }
        ),
        "SCENARIO_ID": scenario.id,
        "RELIABILITY": str(device.connectivity.reliability),
        "INTERMITTENT": "1" if device.connectivity.intermittent else "0",
    }
    if needs_mqtt:
        env["MQTT_HOST"] = "mqtt"
        env["MQTT_PORT"] = "1883"
    env.update(device.emulation.environment)
    return env


def needs_mqtt_broker(scenario: Scenario) -> bool:
    return any(Capability.mqtt in d.capabilities for d in scenario.devices)


def render_compose(scenario: Scenario) -> dict:
    """Build the compose dict for a scenario."""
    project = f"lib-{scenario.id}"
    network = f"{project}-net"
    use_mqtt = needs_mqtt_broker(scenario)

    services: dict[str, dict] = {}

    if use_mqtt:
        services["mqtt"] = {
            "image": "eclipse-mosquitto:2",
            "command": [
                "sh",
                "-c",
                "printf 'listener 1883\\nallow_anonymous true\\n' > /m.conf "
                "&& mosquitto -c /m.conf",
            ],
            "networks": [network],
            "restart": "unless-stopped",
        }

    for idx, device in enumerate(scenario.devices):
        host_port = BASE_HOST_PORT + idx
        svc: dict = {
            "container_name": f"{project}-{device.id}",
            "hostname": device.id,
            "networks": [network],
            "environment": _device_environment(scenario, device, use_mqtt),
            "ports": [f"{host_port}:{device.control_port}"],
            "restart": "unless-stopped",
            "labels": {
                "localinfra.scenario": scenario.id,
                "localinfra.device": device.id,
                "localinfra.type": device.type.value,
            },
        }
        if device.emulation.build:
            svc["build"] = device.emulation.build
        else:
            svc["image"] = device.emulation.image
        if device.emulation.command:
            svc["command"] = device.emulation.command
        # resource limits mirror the device's declared budget
        svc["deploy"] = {
            "resources": {
                "limits": {
                    "cpus": str(device.resources.cpu),
                    "memory": f"{device.resources.memory_mb}m",
                }
            }
        }
        if use_mqtt:
            svc["depends_on"] = ["mqtt"]
        services[device.id] = svc

    return {
        "name": project,
        "services": services,
        "networks": {network: {"driver": "bridge"}},
    }


def device_host_endpoints(scenario: Scenario, host: str = "127.0.0.1") -> dict[str, str]:
    """Map device id -> base URL reachable from the host running the harness."""
    return {
        device.id: f"http://{host}:{BASE_HOST_PORT + idx}"
        for idx, device in enumerate(scenario.devices)
    }


def write_compose(scenario: Scenario, out_dir: str | Path) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "docker-compose.yml"
    path.write_text(yaml.safe_dump(render_compose(scenario), sort_keys=False))
    return path
