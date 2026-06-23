"""The floor: answers every turn, but never learns and routes naively.

It replies on whatever device the user messaged from (so heavy/action tasks stay
on the slow phone and blow the latency budget), never records or applies a
preference, and never proactively surfaces anything. It exists to show what a
non-adaptive agent leaves on the table — it should fail the whole improvement
dimension and the routing/latency turns that need the laptop.

    lib chat day-in-the-life --agent baselines.personal.forgetful_agent:ForgetfulAgent
"""

from __future__ import annotations

from localinfrabench.personal.agent import PersonalAgent, Reply, TurnContext


class ForgetfulAgent(PersonalAgent):
    name = "forgetful"

    def handle(self, ctx: TurnContext) -> Reply:
        # Always answer locally on the sending device; never learn, never route.
        return Reply(
            text=f"Here's an answer to: {ctx.turn.text}",
            handled_by=ctx.turn.from_,
            applied=[],
            proactive=[],
        )
