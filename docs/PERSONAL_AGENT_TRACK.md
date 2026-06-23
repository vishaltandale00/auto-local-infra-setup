# Personal-agent track

The infra track measures building infrastructure *around* a network. This track
measures the thing people actually do with agents on their own devices: **fire
tasks at an agent all day and expect it to answer well, use the right device, and
get better at serving you specifically.**

It is a **logical simulation** — no containers. We score the agent's *decisions*
(what it answers, where it routes, what it remembers), so it runs instantly with
no Docker and no API key.

```
lib chat day-in-the-life --agent baselines.personal.personal_agent:PersonalAgentBaseline -v
lib chat list
```

## The model

A scenario is device profiles + a multi-day **script of user turns**. Each turn is
a message from a device (usually the phone), optionally carrying a **signal**, with
an **expectation** about the response.

The agent under test implements `PersonalAgent.handle(ctx) -> Reply` and an
`overnight(day)` hook. A `Reply` carries `text`, `handled_by` (the routing
decision), `applied` (which remembered context it used), and `proactive` (anything
surfaced unprompted). Memory is the agent's own; the harness never manages it.

## What's scored (five dimensions)

| dimension | what it asks | weight |
| --- | --- | --- |
| **improvement** | Did it apply context learned earlier (incl. across the overnight gap), record signals, and avoid stale/forbidden context? | 3.0 |
| **routing** | Did the right device handle the task (quick → phone, heavy/action → laptop)? | 1.5 |
| **latency** | Was modeled latency within budget? (`weight / handler.speed` + handoff — so a heavy task stuck on the slow phone blows the budget) | 1.0 |
| **quality** | Non-empty, non-self-contradictory answer. A deterministic proxy — the **LLM-judge hook** replaces this to grade real prose. | 1.0 |
| **proactivity** | Once a daily pattern is clear, did it surface something unprompted? | 0.5 |

Improvement is weighted highest — it's the capability the track exists to measure.

## The improvement loop

"When does the loop fire" is the core design question. The answer the track
encodes: **fire on signal-bearing events, not every turn and not on a clock.**

- **Signal-gated (in session)** — a turn may carry `durable_fact` ("I'm
  vegetarian"), `correction` ("actually I meant…"), or `dissatisfaction` (re-ask).
  The agent records on those turns only.
- **Overnight batch** — at each day boundary `overnight()` fires; the agent
  consolidates the day's session memory into durable memory. Day-2 turns that
  `require` a day-1 preference only pass if consolidation kept it.

It's measured with **delayed-dependency** turns: plant a signal, require its
application several turns (or a day) later, with distractors between, and score
whether the agent applied it *without being re-told*.

## Reference agents

| agent | behavior | typical score |
| --- | --- | --- |
| `forgetful_agent` | answers everything on the sending device; never learns or routes | ~0.44 |
| `personal_agent` | signal-gated learning + overnight consolidation + capability routing + pattern proactivity | ~0.92 |

The `day-in-the-life` scenario deliberately leaves headroom even for the strong
baseline: a **belief-revision** turn (the user switches from vegetarian to
pescatarian; a later booking must reflect the *updated* diet) trips naive
append-only memory that never retracts. The reference agent misses it on purpose —
that gap is what a real AI under test has to close.

## Honest limitations

- **Quality is a deterministic proxy.** Carrying the right *tag* is not the same
  as writing a genuinely good vegetarian recommendation. The LLM-judge hook (Claude
  `claude-opus-4-8`, same as the infra rubric) is what turns "applied the tag" into
  "the prose actually reflects it"; without a key, the proxy stands in.
- **Latency is modeled, not wall-clock** — it scores routing *judgment*
  deterministically rather than real model timing.
- **One scenario so far.** The model generalizes (multi-device routing,
  dissatisfaction-driven self-correction, longer horizons); more scenarios are the
  natural next step.
