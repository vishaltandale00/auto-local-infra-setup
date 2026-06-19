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
serves the goals. The result is scored two ways — **deterministic checks** that
verify hard constraints, and an **LLM-judge rubric** that grades design quality.

```
 scenario.yaml ──▶ docker compose ──▶ live network ──▶ AI under test ──▶ scoring ──▶ report
 (devices,           (one container      (control APIs    (builds infra      (checks +     (per-scenario
  conditions,         per device,          per device)      in a workspace)    rubric)       + aggregate)
  goals, rubric)      shared MQTT)
```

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

# 4. Run a scenario end-to-end with a reference agent
lib run 04-family-home --agent baselines.scripted_monitor_agent:ScriptedMonitorAgent
```

`lib run` brings the network up, hands it to the agent, scores the result, tears
the network down, and writes `report.md` / `report.json` under `.runs/<scenario>/`.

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
goals and a live handle to every device, and it builds infrastructure into a
workspace — writing artifacts and standing up services that talk to the device
control APIs. Two reference agents ship in `baselines/`:

- `noop_agent` — builds nothing (the floor; scores near zero).
- `scripted_monitor_agent` — discovers devices, stands up a fleet monitor, runs
  a backup pass, writes an architecture note. A baseline to beat.

See [docs/AGENT_INTERFACE.md](docs/AGENT_INTERFACE.md) to wire in a real agent
(e.g. a Claude-driven coding agent or a managed agent).

## Scoring

Each scenario's headline score in `[0, 1]` combines:

- **Automated checks** — deterministic probes of the live network and the
  workspace (every device monitored? backups present? service reachable?).
- **LLM-judge rubric** — a judge model scores design-quality dimensions 0–5
  against the goals and conditions.

When the rubric is unavailable (no key), the automated score stands alone.
Details and the honest list of what's fully implemented vs. scaffolded are in
[docs/SCORING.md](docs/SCORING.md).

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

v0.1 — the harness, emulation, scenarios, and the deterministic + rubric scoring
paths are implemented and run end-to-end (verified on Docker). Some advanced
checks (e.g. forced-partition chaos testing for `survives_outage`) are scaffolded
and reported as `skipped` rather than silently passed — see
[docs/SCORING.md](docs/SCORING.md). Contributions of scenarios and agent adapters
are welcome.

## License

MIT — see [LICENSE](LICENSE).
