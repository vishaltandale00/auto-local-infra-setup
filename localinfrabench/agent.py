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

from .compose import device_host_endpoints, needs_mqtt_broker
from .schema import Scenario


@dataclass
class DeviceHandle:
    """Everything the agent needs to act on one device."""

    id: str
    name: str
    type: str
    capabilities: list[str]
    endpoint: str  # base URL of the device control API, reachable from the host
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
            "instructions": (
                "Build infrastructure that serves the goals above for this local "
                "network. Each device exposes an HTTP control API at its endpoint "
                "(GET /meta, /health, /state, /storage; POST /storage). Write all "
                "artifacts (configs, scripts, IaC, notes) under the workspace. If "
                "you stand up a service, register it by writing "
                "workspace/services/<name>.json with at least "
                "{\"name\", \"url\", \"purpose\", \"covers\": [device_ids]}."
            ),
        }


def build_context(scenario: Scenario, workspace: str | Path, host: str = "127.0.0.1") -> AgentContext:
    workspace = Path(workspace)
    (workspace / "services").mkdir(parents=True, exist_ok=True)
    endpoints = device_host_endpoints(scenario, host=host)
    handles = [
        DeviceHandle(
            id=d.id,
            name=d.name,
            type=d.type.value,
            capabilities=[c.value for c in d.capabilities],
            endpoint=endpoints[d.id],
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
