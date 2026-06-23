# Local Infrastructure Benchmark

A benchmark for measuring an AI system's ability to **build infrastructure around
a local network of heterogeneous environments** — the kind of messy, real-world
networks people actually have.

A personal network might be a phone, a laptop, a desktop, and a cloud workspace.
A house adds smart bulbs, thermostats, cameras, sensors, a NAS, a router. Bigger
properties add zones, edge gateways, storage clusters, and flaky links. Some
setups are trivial; some are sprawling. This benchmark spans that range and asks:
*given a live network like this and the goals its owner cares about, how well can
an AI system build the infrastructure to serve them?*

Each scenario is a network of **real containers** (one per device), run under
**varying conditions** (intermittency, packet loss, partitions, resource limits).
The task is **open-ended**: the AI is free to build whatever infrastructure best
serves the goals — but the deliverable is **deployable infrastructure-as-code**.
The harness **applies that code in the sandbox**, then **plays a live stream of
events** at the network — the user issuing commands, devices reporting motion,
presence changing, readings spiking — and scores whether the AI's *deployed*
infrastructure adapts to them in real time. Scoring has three parts: **build-once
checks** (the system at rest), **adaptation** (how it handles the event stream —
dominant on harder scenarios), and an **LLM-judge rubric** (design quality).

```
 scenario.yaml ─▶ compose up ─▶ AI emits IaC ─▶ harness applies it ─▶ play event stream ─▶ score ─▶ report
 (devices,         (one           (deploy/        (docker compose up    (user + device      (build +   (per-scenario
  conditions,       container       compose +       on the device         events injected     adapt +    + aggregate)
  goals, events,    per device)     scripts)        network)              in real time)       rubric)
  rubric)
                                                         │
                                                         └─▶ re-apply ─▶ does the state return? (reproducibility)
```

Two properties fall out of this design:
- The signal comes from *running the agent's code*, so a one-off manual mutation
  has nothing to run — it can't pass, and it can't be reproduced.
- The signal comes from *reacting to events that happen after the AI is gone*, so
  a static build can't fake it. This is why a fixed monitor+backup recipe, which
  used to score 1.00, now scores far lower on the scenarios with real activity.

## Why this is hard

The interesting difficulty isn't any one device — it's the **heterogeneity and
the conditions**. A good answer has to:

- **Cover every device**, from a 32 MB battery sensor to a 16-core server.
- **Fit the conditions**: put the control plane on always-on infra, treat mobile
  devices as intermittent, keep working when a zone partitions.
- **Serve the actual goals**: backups, monitoring, automation, security — not
  produce a pile of config that ignores half the network.

## Quick start

```bash
# 1. Install the harness
make install            # or: pip install -e ".[dev]"

# 2. Build the device simulator image (one image, many device personalities)
make build-device       # docker build -t localinfra/device:latest devices/base

# 3. See what's available
lib list

# 4. Run a scenario end-to-end with a reference agent (+ reproducibility gate)
lib run 04-family-home --agent baselines.scripted_monitor_agent:ScriptedMonitorAgent --verify-reproducible
```

`lib run` brings the network up, lets the agent emit its infrastructure-as-code,
**applies that code** onto the device network, scores the running result,
optionally re-applies it to check reproducibility, tears everything down, and
writes `report.md` / `report.json` under `.runs/<scenario>/`.

To enable the LLM-judge half of scoring, install the judge extra and set a key:

```bash
pip install -e ".[judge]"
export ANTHROPIC_API_KEY=sk-ant-...      # judge model: claude-opus-4-8
```

Without a key, the benchmark still runs and reports the deterministic score.

## The scenarios

| id | difficulty | devices | the gist |
| --- | --- | --- | --- |
| `solo-laptop` | trivial | 3 | laptop + phone + cloud; back up the laptop, see who's online |
| `personal-devices` | medium | 5 | phone, laptop, desktop, cloud, router; unify a personal fleet |
| `studio-smart-home` | easy | 7 | bulbs, thermostat, speaker + laptop/phone; presence automation |
| `family-home` | hard | 15 | full house: IoT + computers + NAS + cameras; backups, automation, security |
| `smart-home-pro` | extreme | 20 | two-zone estate with a partitioning annex, NAS cluster, tiered backups |

The range is the point — see [docs/WRITING_SCENARIOS.md](docs/WRITING_SCENARIOS.md)
to add your own.

## What an AI under test plugs into

The AI implements a tiny contract (`Agent.run(ctx)`): it's handed a brief with the
goals and a live handle to every device, and it writes **deployable
infrastructure-as-code** into `ctx.deploy_dir` (at minimum a `docker-compose.yml`
whose services join the device network). The harness applies it and tests the
running result. Two reference agents ship in `baselines/`:

- `noop_agent` — produces no code (the floor: `deployed=no`, scores near zero).
- `scripted_monitor_agent` — emits a real compose stack (monitor + backup) that
  the harness deploys. Good at the static build, **poor at the event stream**
  (adaptation ≈ 0) — it shows what a build-once solution leaves on the table.
- `reactive_agent` — deploys a controller that polls device `/events` and reacts
  (presence→lighting, motion→lighting/security, thermostat spike→correction, user
  "backup now"→on-demand replication). The baseline that actually adapts.

See [docs/AGENT_INTERFACE.md](docs/AGENT_INTERFACE.md) to wire in a real agent
(e.g. a Claude-driven coding agent or a managed agent).

## Scoring

Each scenario's headline score in `[0, 1]` combines:

- **Build-once checks** — deterministic probes of the *deployed* system at rest
  (every device monitored? backups replicated? services reachable?).
- **Adaptation** — the fraction of live events the deployed system handled
  correctly within deadline (dominant on harder scenarios).
- **LLM-judge rubric** — design-quality dimensions scored 0–5.

The two reference agents make the point. Both deploy real, reproducible code and
ace the *build-once* checks — but only the reactive one handles the **event
stream**, and that's what the score now turns on (deterministic halves, no rubric;
`build / adapt → score`):

| scenario | difficulty | `scripted_monitor` (static) | `reactive` (handles events) |
| --- | --- | --- | --- |
| solo-laptop | trivial | 1.00 / 0.33 → **0.73** | 1.00 / 1.00 → **1.00** |
| personal-devices | medium | 1.00 / 0.50 → **0.70** | 1.00 / 1.00 → **1.00** |
| studio-smart-home | easy | 0.75 / 0.00 → **0.38** | 1.00 / 1.00 → **1.00** |
| family-home | hard | 0.86 / 0.17 → **0.37** | 1.00 / 1.00 → **1.00** |
| smart-home-pro | extreme | 0.78 / 0.14 → **0.30** | 1.00 / 0.86 → **0.89** |

The scripted monitor+backup used to score 1.00 across the board; once the network
is live it lands 0.30–0.73, dragged down by every event it ignores. The reactive
agent recovers most of that — but still misses an event on the extreme scenario
(0.89), so even it has headroom. (`noop` produces no code, `deployed=no`, ~0.33.)
Details and the honest list of what's fully implemented vs. scaffolded are in
[docs/SCORING.md](docs/SCORING.md).

## Two tracks

The benchmark has two complementary tracks:

- **Infra track** (`lib run`) — build deployable infrastructure-as-code *around* a
  containerized device network and adapt it to a live event stream. Everything
  above describes this track.
- **Personal-agent track** (`lib chat`) — how people actually use agents on their
  own devices: fire tasks at an agent all day and have it answer well, route to the
  right device, and **get better at serving you** (learning event-drivenly,
  in-session and overnight). A logical simulation — no Docker, no API key needed.
  See [docs/PERSONAL_AGENT_TRACK.md](docs/PERSONAL_AGENT_TRACK.md).

```bash
lib chat day-in-the-life --agent baselines.personal.personal_agent:PersonalAgentBaseline -v
```

The reference agents bracket it: a forgetful one (~0.44) vs. one that learns and
routes (~0.92, deliberately short of perfect — it misses a belief-revision turn
where a preference changes and naive memory never retracts).

## Repository layout

```
localinfrabench/        the infra-track harness (schema, compose, network, scoring, CLI)
localinfrabench/personal/  the personal-agent track (schema, runner, scoring)
devices/base/           the universal device simulator image
scenarios/              infra-track scenarios (scenario.yaml)
personal_scenarios/     personal-agent-track scenarios (task-stream scripts)
baselines/              reference agents for both tracks
docs/                   design, spec, scoring, agent interface, authoring, personal track
tests/                  unit tests for both tracks
```

## Status

v0.3 — the network is now **live**: the harness deploys the agent's
infrastructure-as-code, plays a real stream of user + device events at it, and
scores how the deployment **adapts** (dominant on harder scenarios), alongside
build-once correctness and the rubric. Harness, event-driven device simulator, all
5 scenarios with workloads, three reference agents (noop / scripted / reactive),
and the build-once + adaptation + rubric scoring paths run end-to-end (verified on
Docker, trivial → extreme). The one scaffolded piece is the forced-partition chaos
test for `survives_outage`, reported as `skipped` rather than silently passed — see
[docs/SCORING.md](docs/SCORING.md). Contributions of scenarios and agent adapters
are welcome.

## License

MIT — see [LICENSE](LICENSE).
