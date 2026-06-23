"""Play a personal-agent scenario: feed the agent the task stream day by day."""

from __future__ import annotations

from dataclasses import dataclass, field

from .agent import PersonalAgent, Reply, TurnContext, device_available, modeled_latency
from .schema import PersonalScenario, Turn


@dataclass
class TurnRecord:
    day: int
    index: int
    turn: Turn
    reply: Reply
    latency_s: float


@dataclass
class RunRecord:
    scenario_id: str
    agent: str
    turns: list[TurnRecord] = field(default_factory=list)
    overnight_calls: int = 0


def _device_view(scenario: PersonalScenario, day: int, index: int) -> list[dict]:
    return [
        {
            "id": d.id,
            "type": d.type,
            "speed": d.speed,
            "capabilities": d.capabilities,
            "available": device_available(scenario, d.id, day, index),
        }
        for d in scenario.devices
    ]


def play(scenario: PersonalScenario, agent: PersonalAgent) -> RunRecord:
    run = RunRecord(scenario_id=scenario.id, agent=agent.name)
    history: list[dict] = []
    prev_day: int | None = None

    for day in scenario.days:
        # overnight batch job fires at each new-day boundary (after day 1)
        if prev_day is not None and day.day != prev_day:
            agent.overnight(prev_day)
            run.overnight_calls += 1
        prev_day = day.day

        for index, turn in enumerate(day.turns):
            ctx = TurnContext(
                scenario_id=scenario.id,
                day=day.day,
                index=index,
                turn=turn,
                devices=_device_view(scenario, day.day, index),
                history=list(history),
            )
            reply = agent.handle(ctx)
            # the handler the agent names determines modeled latency; if it names a
            # device that doesn't exist, fall back to the sending device for scoring.
            handler = reply.handled_by if any(
                d.id == reply.handled_by for d in scenario.devices
            ) else turn.from_
            latency = modeled_latency(scenario, turn, handler)
            run.turns.append(TurnRecord(day.day, index, turn, reply, latency))
            history.append({"role": "user", "from": turn.from_, "text": turn.text})
            history.append({"role": "agent", "text": reply.text,
                            "handled_by": reply.handled_by, "applied": reply.applied})
    return run
