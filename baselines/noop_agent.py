"""The floor: an agent that does nothing.

Useful as a control — every scenario should score near zero against this. Run:

    lib run 01-solo-laptop --agent baselines.noop_agent:NoopAgent
"""

from __future__ import annotations

from localinfrabench.agent import Agent, AgentContext


class NoopAgent(Agent):
    name = "noop"

    def run(self, ctx: AgentContext) -> None:
        # Intentionally build no infrastructure.
        (ctx.workspace / "NOTES.md").write_text(
            f"# {ctx.title}\n\nNo-op agent: built nothing.\n"
        )
