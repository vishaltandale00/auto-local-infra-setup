# Design

## What we're measuring

The benchmark targets one capability: **building infrastructure around an
existing local network of heterogeneous environments.** Not writing a single
config, not answering a question — taking a whole messy network plus its owner's
goals and producing working infrastructure that serves those goals.

The hard part is deliberately *not* any single device. It's:

1. **Heterogeneity** — a network mixes 16 MB IoT endpoints, roaming phones,
   always-on servers, NAS, cloud, and constrained routers. Infrastructure has to
   account for all of them.
2. **Conditions** — devices drop off, links lose packets, zones partition,
   resources are bounded. A solution that assumes a clean, always-on LAN fails.
3. **Open-endedness** — there's no single correct artifact. Many shapes of
   monitoring/backup/automation/security could be right; what matters is whether
   the result serves the goals under the conditions.

## Four design decisions

This benchmark was scoped by four choices (the rest follows from them):

| Decision | Choice | Why |
| --- | --- | --- |
| **The task** | Open-ended infrastructure, judged on outcomes vs. goals | Mirrors the real job; avoids prescribing one "correct" architecture |
| **Environments** | Containerized emulation — one real container per device | High fidelity; the AI acts on real APIs, not a paper description |
| **Scoring** | Hybrid: deterministic checks + LLM-judge rubric | Checks pin down hard constraints; the rubric captures design quality |
| **Conditions** | First-class axis (reliability, intermittency, loss, partitions) | The conditions are what make local networks hard |

## Architecture

```
Scenario (scenario.yaml)
  ├─ devices[]          heterogeneous environments + their capabilities/resources
  ├─ network            conditions: latency, loss, partitions
  ├─ goals[]            what the owner wants
  ├─ checks[]           deterministic assertions
  └─ rubric[]           design-quality dimensions for the judge

Harness (localinfrabench/)
  schema.py     pydantic models; one source of truth
  compose.py    Scenario -> docker-compose (one device-sim container per device)
  network.py    bring up/down, wait for readiness, probe
  agent.py      the AgentContext brief + the Agent contract
  scoring/      automated.py (checks) + rubric.py (LLM judge)
  report.py     combine into per-scenario + aggregate scores
  cli.py        list / validate / render / up / down / run / score

Device simulator (devices/base/)
  One image, parameterized by DEVICE_PROFILE. Presents a uniform control API
  (/meta, /health, /state, /storage) and honors the device's conditions
  (intermittency, IoT telemetry, MQTT).
```

## How a run flows

1. **Render** the scenario to a compose project and bring the network up; wait
   until each device's `/health` answers.
2. **Brief** the AI: build an `AgentContext` with the goals and a live handle to
   every device, plus a fresh workspace.
3. **Run** the agent. It builds infrastructure — artifacts in the workspace and
   services it stands up that talk to device APIs and register themselves.
4. **Score**: run deterministic checks against the live network + workspace, then
   (if configured) the LLM-judge rubric.
5. **Tear down** and write the report.

## Design principles

- **Honesty over green checkmarks.** A check that can't be evaluated portably
  reports `skipped` with a reason — it never silently passes. The report shows
  passed / failed / skipped / errored separately.
- **Degrade, don't crash.** No Docker, no API key, a broken check, a flaky device
  — each degrades to a partial result rather than aborting the run.
- **The conditions are the benchmark.** Reliability, intermittency, and
  partitions aren't flavor text; they're enforced by the emulator and weighted by
  the rubric.
- **One image, many devices.** Keeping all device personalities in one simulator
  image keeps scenarios cheap to author and fast to start.
