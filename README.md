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
The harness **applies that code in the sandbox**, probes the running result, and
then **re-applies it to verify reproducibility**. The result is scored two ways —
**deterministic checks** against the deployed system, and an **LLM-judge rubric**
that grades design quality.

```
 scenario.yaml ─▶ compose up ─▶ live network ─▶ AI emits IaC ─▶ harness applies it ─▶ probe + score ─▶ report
 (devices,         (one           (control APIs   (deploy/        (docker compose up   (checks vs      (score +
  conditions,       container       per device)     compose +       on the device        the running    deployed +
  goals, rubric)    per device)                     scripts)        network)             system)        reproducible)
                                                                         │
                                                                         └─▶ re-apply ─▶ does the state return? (reproducibility)
```

Because the signal comes from *running the agent's code*, a one-off manual
mutation has nothing to run — it can't pass, and it can't be reproduced.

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
- `scripted_monitor_agent` — emits a real compose stack (a fleet-monitor service
  + a backup-runner service) that the harness deploys onto the device network. A
  baseline to beat.

See [docs/AGENT_INTERFACE.md](docs/AGENT_INTERFACE.md) to wire in a real agent
(e.g. a Claude-driven coding agent or a managed agent).

## Scoring

Each scenario's headline score in `[0, 1]` combines:

- **Automated checks** — deterministic probes of the *deployed* system (every
  device monitored? backups actually replicated? the automation service
  reachable?), plus `deployed` and `reproducible` flags.
- **LLM-judge rubric** — a judge model scores design-quality dimensions 0–5
  against the goals and conditions.

When the rubric is unavailable (no key), the automated score stands alone. On the
bundled scenarios the scripted baseline already shows a real gradient from the
deterministic half alone — it aces the simple backup/monitor scenarios and falls
short on the ones that need automation, security, or partition-tolerance:

| scenario | difficulty | scripted baseline (automated only) |
| --- | --- | --- |
| solo-laptop | trivial | 1.00 |
| personal-devices | medium | 1.00 |
| studio-smart-home | easy | 0.75 |
| family-home | hard | 0.86 |
| smart-home-pro | extreme | 0.78 |

(`noop` scores ~0.33 with `deployed=no` everywhere.) Details and the honest list
of what's fully implemented vs. scaffolded are in [docs/SCORING.md](docs/SCORING.md).

## Repository layout

```
localinfrabench/      the harness (schema, compose, network, scoring, CLI)
devices/base/         the universal device simulator image
scenarios/            one directory per scenario (scenario.yaml)
baselines/            reference agents implementing the contract
docs/                 design, spec, scoring, agent interface, authoring guide
tests/                schema + loader unit tests
```

## Status

v0.2 — the deliverable is now **deployable infrastructure-as-code**: the harness
applies the agent's code onto the live device network, scores the running system,
and verifies reproducibility by re-applying it. Harness, emulation, all 5
scenarios, both reference agents, and the deterministic + rubric scoring paths run
end-to-end (verified on Docker across trivial → extreme). The one scaffolded piece
is the forced-partition chaos test for `survives_outage`, reported as `skipped`
rather than silently passed — see [docs/SCORING.md](docs/SCORING.md).
Contributions of scenarios and agent adapters are welcome.

## License

MIT — see [LICENSE](LICENSE).
