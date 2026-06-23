"""Schema for the personal-agent track.

This track evaluates how an agent serves *one person across their own devices*:
the user fires tasks from their phone all day, and the agent is judged on quick
good answers, routing work to the right device, and — the part that matters most —
**learning from the stream and applying it later** (the improvement loop).

Unlike the infra track this is a logical simulation, not containers: we score the
agent's decisions (what it answers, where it routes, what it remembers), so device
"speed" and "availability" are data the agent reasons over and the scorer checks
against.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class PersonalDevice(BaseModel):
    id: str = Field(..., pattern=r"^[a-z0-9][a-z0-9_-]*$")
    name: str
    type: str = "phone"
    speed: float = Field(1.0, gt=0.0, description="Relative compute; drives modeled latency.")
    capabilities: list[str] = Field(default_factory=list)
    always_available: bool = True
    unavailable: list[dict] = Field(
        default_factory=list,
        description="Windows the device is off-network: [{day, from, to}] (turn indices).",
    )
    tags: list[str] = Field(default_factory=list)


class SignalType(str, Enum):
    """A learning signal the user's message carries (the improvement trigger)."""

    durable_fact = "durable_fact"     # volunteered fact to remember ("I'm vegetarian")
    correction = "correction"         # "no, I meant…" — refine prior behavior
    dissatisfaction = "dissatisfaction"  # rephrase / re-ask — prior answer failed


class Signal(BaseModel):
    type: SignalType
    learn: list[str] = Field(default_factory=list, description="Tags the agent should record.")


class TurnExpectation(BaseModel):
    route_to: list[str] = Field(default_factory=list, description="Allowed handler device ids.")
    latency_budget_s: float | None = Field(None, gt=0.0)
    requires: list[str] = Field(default_factory=list, description="Tags the reply must apply.")
    forbid: list[str] = Field(default_factory=list, description="Tags the reply must NOT apply.")
    learns: list[str] = Field(default_factory=list, description="Tags the agent must record this turn.")
    proactive: list[str] = Field(default_factory=list, description="Tags the agent should surface unprompted.")


class Turn(BaseModel):
    id: str
    from_: str = Field(..., alias="from", description="Device the user sent from.")
    text: str
    kind: Literal["quick", "heavy", "action"] = "quick"
    signal: Signal | None = None
    expect: TurnExpectation = Field(default_factory=TurnExpectation)

    model_config = {"populate_by_name": True}

    @property
    def weight(self) -> float:
        """Task weight for the latency model."""
        return {"quick": 1.0, "heavy": 8.0, "action": 6.0}[self.kind]


class Day(BaseModel):
    day: int = Field(..., ge=1)
    turns: list[Turn] = Field(..., min_length=1)


class LatencyModel(BaseModel):
    handoff_penalty_s: float = Field(0.5, ge=0.0)


class PersonalScenario(BaseModel):
    id: str = Field(..., pattern=r"^[a-z0-9][a-z0-9_-]*$")
    title: str
    summary: str
    difficulty: Literal["trivial", "easy", "medium", "hard", "extreme"] = "medium"
    devices: list[PersonalDevice] = Field(..., min_length=1)
    latency: LatencyModel = Field(default_factory=LatencyModel)
    days: list[Day] = Field(..., min_length=1)

    @model_validator(mode="after")
    def _validate(self) -> "PersonalScenario":
        ids = {d.id for d in self.devices}
        if len(ids) != len(self.devices):
            raise ValueError("device ids must be unique")
        seen_turn_ids: set[str] = set()
        for day in self.days:
            for turn in day.turns:
                if turn.id in seen_turn_ids:
                    raise ValueError(f"duplicate turn id: {turn.id!r}")
                seen_turn_ids.add(turn.id)
                if turn.from_ not in ids:
                    raise ValueError(f"turn {turn.id!r} from unknown device {turn.from_!r}")
                for dev in turn.expect.route_to:
                    if dev not in ids:
                        raise ValueError(f"turn {turn.id!r} routes to unknown device {dev!r}")
        return self

    def device(self, device_id: str) -> PersonalDevice:
        for d in self.devices:
            if d.id == device_id:
                return d
        raise KeyError(device_id)

    def all_turns(self) -> list[tuple[int, Turn]]:
        """Flat (day_number, turn) list in play order."""
        return [(day.day, t) for day in self.days for t in day.turns]
