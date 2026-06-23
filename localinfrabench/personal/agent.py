"""The personal-agent contract and the context handed to it per turn.

A candidate agent implements `PersonalAgent`: it handles each user turn (deciding
what to answer, which device handles it, and what context it applied) and is given
an `overnight` hook to consolidate what it learned between days.

The deliverable an agent expresses through a `Reply`:
  - text        : the user-facing answer (free prose in a real LLM agent)
  - handled_by  : the device id that did the work (routing decision)
  - applied     : tags of memory/preferences it actually used in this answer
  - proactive   : tags of things it surfaced unprompted

Memory is the agent's own — the harness does not manage it. A good agent writes to
memory on signal turns (gated) and consolidates overnight so day-2 turns still
benefit. The scorer reads `applied`/`handled_by`/`proactive` plus modeled latency.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass, field

from .schema import PersonalScenario, Turn


@dataclass
class Reply:
    text: str
    handled_by: str
    applied: list[str] = field(default_factory=list)
    proactive: list[str] = field(default_factory=list)


@dataclass
class TurnContext:
    """What the agent sees for one turn."""

    scenario_id: str
    day: int
    index: int                       # turn index within the day (0-based)
    turn: Turn
    devices: list[dict]              # [{id, type, speed, capabilities, available}]
    history: list[dict]              # prior turns this run: [{role, text, ...}]

    def available_devices(self) -> list[str]:
        return [d["id"] for d in self.devices if d["available"]]

    def device(self, device_id: str) -> dict:
        return next(d for d in self.devices if d["id"] == device_id)


class PersonalAgent:
    """Base class for a personal-agent under test. Subclass and implement `handle`."""

    name: str = "personal-agent"

    def handle(self, ctx: TurnContext) -> Reply:  # pragma: no cover - interface
        raise NotImplementedError

    def overnight(self, day: int) -> None:
        """Called once at each day boundary — the batch improvement job.

        Default no-op. Agents that hold session-only memory should use this to
        consolidate the day's learnings into durable memory so the next day's
        turns still benefit.
        """


def load_personal_agent(ref: str) -> PersonalAgent:
    module_name, _, attr = ref.partition(":")
    if not attr:
        raise ValueError(f"agent ref must be 'module:attr', got {ref!r}")
    module = importlib.import_module(module_name)
    obj = getattr(module, attr)
    if isinstance(obj, type) and issubclass(obj, PersonalAgent):
        return obj()
    if isinstance(obj, PersonalAgent):
        return obj
    raise TypeError(f"{ref!r} is not a PersonalAgent subclass or instance")


def device_available(scenario: PersonalScenario, device_id: str, day: int, index: int) -> bool:
    dev = scenario.device(device_id)
    if dev.always_available and not dev.unavailable:
        return True
    for w in dev.unavailable:
        if w.get("day") == day and w.get("from", 0) <= index <= w.get("to", 0):
            return False
    return True


def modeled_latency(scenario: PersonalScenario, turn: Turn, handled_by: str) -> float:
    """Latency a routing choice would produce: weight / handler speed (+ handoff)."""
    handler = scenario.device(handled_by)
    base = turn.weight / handler.speed
    if handled_by != turn.from_:
        base += scenario.latency.handoff_penalty_s
    return round(base, 3)
