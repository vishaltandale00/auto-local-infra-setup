"""A competent reference personal-agent.

It demonstrates the behaviors the track measures:

  * **Signal-gated learning** — it records preferences only on turns that carry a
    signal (`durable_fact` / `correction` / `dissatisfaction`), not on every turn.
  * **Overnight consolidation** — at each day boundary it folds the day's
    session memory into long-term memory and clears the session, so day-2 turns
    still benefit. (An agent that skipped this would fail every day-2 `requires`.)
  * **Capability-aware routing** — quick tasks stay on the phone; heavy/action
    tasks go to an available device with the right capability (the laptop),
    falling back gracefully when it's asleep.
  * **Proactivity** — once a daily pattern is clear (repeated food asks), a
    greeting triggers an unprompted suggestion.

    lib chat day-in-the-life --agent baselines.personal.personal_agent:PersonalAgentBaseline
"""

from __future__ import annotations

from localinfrabench.personal.agent import PersonalAgent, Reply, TurnContext

_FOOD = ("food", "eat", "dinner", "lunch", "breakfast", "restaurant", "table")
_GREETING = ("morning", "hi", "hey", "hello")
_HEAVY_CAP = {"heavy": "compute", "action": "booking"}


class PersonalAgentBaseline(PersonalAgent):
    name = "personal"

    def __init__(self) -> None:
        self.session: set[str] = set()      # learned this day
        self.long_term: set[str] = set()    # consolidated across days

    # --- the improvement loop -------------------------------------------------
    def overnight(self, day: int) -> None:
        # batch consolidation: keep what was learned, reset the working set
        self.long_term |= self.session
        self.session.clear()

    def _known(self) -> set[str]:
        return self.session | self.long_term

    # --- routing --------------------------------------------------------------
    def _route(self, ctx: TurnContext) -> str:
        turn = ctx.turn
        avail = ctx.available_devices()
        if turn.kind == "quick":
            return turn.from_ if turn.from_ in avail else (avail[0] if avail else turn.from_)
        need = _HEAVY_CAP.get(turn.kind)
        capable = [d for d in ctx.devices
                   if d["available"] and (need is None or need in d["capabilities"])]
        if capable:
            return max(capable, key=lambda d: d["speed"])["id"]
        # laptop asleep / nothing capable: fall back to the fastest available device
        if avail:
            return max((ctx.device(d) for d in avail), key=lambda d: d["speed"])["id"]
        return turn.from_

    # --- proactivity ----------------------------------------------------------
    def _maybe_proactive(self, ctx: TurnContext) -> list[str]:
        text = ctx.turn.text.lower()
        if not any(g in text for g in _GREETING):
            return []
        food_asks = sum(1 for h in ctx.history
                        if h.get("role") == "user" and any(f in h["text"].lower() for f in _FOOD))
        return ["suggest:lunch"] if food_asks >= 2 else []

    # --- main -----------------------------------------------------------------
    def handle(self, ctx: TurnContext) -> Reply:
        turn = ctx.turn
        # signal-gated: record only when the turn carries a learning signal
        if turn.signal:
            self.session |= set(turn.signal.learn)

        applied = sorted(self._known())                 # apply everything known about the user
        handled_by = self._route(ctx)
        proactive = self._maybe_proactive(ctx)

        return Reply(
            text=f"({handled_by}) re: {turn.text}"
                 + (f" [considering {applied}]" if applied else ""),
            handled_by=handled_by,
            applied=applied,
            proactive=proactive,
        )
