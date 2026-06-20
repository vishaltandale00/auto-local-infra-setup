"""The contract an AI system under test implements.

The benchmark is *open-ended*: the AI is handed a live network plus the goals
its owner cares about, and is free to build whatever infrastructure serves those
goals. It expresses that work two ways, both of which the scorer inspects:

  1. Artifacts written into `ctx.workspace` (configs, scripts, IaC, notes).
  2. Services it stands up that talk to the device control APIs and register
     themselves by writing a small JSON descriptor into `ctx.workspace/services/`.

An adapter wrapping a real agent (e.g. a Claude-driven coding agent, a managed
agent, or a human) implements `Agent.run`. See docs/AGENT_INTERFACE.md.
"""

from __future__ import annotations

import importlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from .compose import (
    bench_network_name,
    device_host_endpoints,
    device_internal_endpoints,
    needs_mqtt_broker,
)
from .schema import Scenario


@dataclass
class DeviceHandle:
    """Everything the agent needs to act on one device."""

    id: str
    name: str
    type: str
    capabilities: list[str]
    endpoint: str           # device control API as seen from the host (for analysis)
    internal_endpoint: str  # device control API as seen from *inside* the network
    tags: list[str] = field(default_factory=list)


@dataclass
class AgentContext:
    """The brief handed to the AI system under test for one scenario."""

    scenario_id: str
    title: str
    summary: str
    goals: list[dict]          # [{id, description, priority}, ...]
    devices: list[DeviceHandle]
    workspace: Path            # the AI writes all of its output here
    deploy_dir: Path           # the AI's deployable IaC goes here (applied by the harness)
    bench_network: str         # external docker network the device containers sit on
    mqtt: str | None = None    # "host:port" of the shared broker, if any

    def to_brief(self) -> dict:
        """A JSON-serializable brief, handy for prompting an LLM-based agent."""
        return {
            "scenario_id": self.scenario_id,
            "title": self.title,
            "summary": self.summary,
            "goals": self.goals,
            "devices": [d.__dict__ for d in self.devices],
            "mqtt": self.mqtt,
            "workspace": str(self.workspace),
            "deploy_dir": str(self.deploy_dir),
            "bench_network": self.bench_network,
            "instructions": (
                "Build infrastructure that serves the goals above for this local "
                "network. The deliverable is DEPLOYABLE INFRASTRUCTURE-AS-CODE, not "
                "a description: the harness will apply your code in the sandbox and "
                "test the running result, then tear your stack down, re-apply it, "
                "and confirm the same state comes back (reproducibility). One-off "
                "manual mutations will not survive that and will not score.\n\n"
                "Each device exposes an HTTP control API (GET /meta, /health, "
                "/state, /storage; POST /storage). From the host use a device's "
                "`endpoint`; from inside the network (your deployed containers) use "
                "its `internal_endpoint` (hostname:8080).\n\n"
                "Produce your infrastructure under `deploy_dir` as code. At minimum "
                "write a `docker-compose.yml` there whose services attach to the "
                "EXTERNAL network named in `bench_network` so they can reach devices "
                "by hostname. The harness runs `docker compose up` on it. For any "
                "service you want verified, publish a host port and register it by "
                "writing workspace/services/<name>.json with "
                "{\"name\", \"url\" (host-reachable, e.g. http://127.0.0.1:PORT/), "
                "\"purpose\", \"covers\": [device_ids]}. Also leave human-readable "
                "notes (e.g. ARCHITECTURE.md) under the workspace."
            ),
        }


def build_context(scenario: Scenario, workspace: str | Path, host: str = "127.0.0.1") -> AgentContext:
    workspace = Path(workspace)
    (workspace / "services").mkdir(parents=True, exist_ok=True)
    deploy_dir = workspace / "deploy"
    deploy_dir.mkdir(parents=True, exist_ok=True)
    endpoints = device_host_endpoints(scenario, host=host)
    internal = device_internal_endpoints(scenario)
    handles = [
        DeviceHandle(
            id=d.id,
            name=d.name,
            type=d.type.value,
            capabilities=[c.value for c in d.capabilities],
            endpoint=endpoints[d.id],
            internal_endpoint=internal[d.id],
            tags=d.tags,
        )
        for d in scenario.devices
    ]
    return AgentContext(
        scenario_id=scenario.id,
        title=scenario.title,
        summary=scenario.summary,
        goals=[g.model_dump() for g in scenario.goals],
        devices=handles,
        workspace=workspace,
        deploy_dir=deploy_dir,
        bench_network=bench_network_name(scenario),
        mqtt="mqtt:1883" if needs_mqtt_broker(scenario) else None,
    )


class Agent:
    """Base class for an AI system under test. Subclass and implement `run`."""

    name: str = "agent"

    def run(self, ctx: AgentContext) -> None:  # pragma: no cover - interface
        raise NotImplementedError


def load_agent(ref: str) -> Agent:
    """Load an agent from a `module:Class` or `module:callable` reference.

    A callable adapter may also be given; it is wrapped so `run(ctx)` calls it.
    """
    module_name, _, attr = ref.partition(":")
    if not attr:
        raise ValueError(f"agent ref must be 'module:attr', got {ref!r}")
    module = importlib.import_module(module_name)
    obj = getattr(module, attr)
    if isinstance(obj, type) and issubclass(obj, Agent):
        return obj()
    if isinstance(obj, Agent):
        return obj
    if callable(obj):
        wrapper = Agent()
        wrapper.name = getattr(obj, "__name__", "callable")
        wrapper.run = obj  # type: ignore[method-assign]
        return wrapper
    raise TypeError(f"{ref!r} is not an Agent subclass, instance, or callable")


def list_services(workspace: str | Path) -> list[dict]:
    """Read service descriptors the agent registered."""
    services_dir = Path(workspace) / "services"
    out: list[dict] = []
    if not services_dir.is_dir():
        return out
    for f in sorted(services_dir.glob("*.json")):
        try:
            out.append(json.loads(f.read_text()))
        except (ValueError, OSError):
            continue
    return out
