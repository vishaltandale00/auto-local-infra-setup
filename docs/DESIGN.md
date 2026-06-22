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
4. **Adaptation** — the network is *live*. After the AI builds, the user issues
   commands and devices report motion, presence, and spikes. Infrastructure that
   is correct at rest but ignores the event stream is not actually doing the job.
   This is the axis that separates building a system from leaving a tidy snapshot.

## Four design decisions

This benchmark was scoped by four choices (the rest follows from them):

| Decision | Choice | Why |
| --- | --- | --- |
| **The task** | Open-ended infrastructure delivered as deployable code, judged on the running result vs. goals | Mirrors the real job (the deliverable is re-runnable IaC); avoids prescribing one "correct" architecture; closes the "one-off mutation" loophole |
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
  network.py    bring devices up/down; apply/destroy the agent's IaC stack; probe
  workload.py   play the scenario's event timeline against the live network
  agent.py      the AgentContext brief (goals, device handles, deploy_dir) + contract
  scoring/      automated.py (build-once) + adaptation.py (event stream) + rubric.py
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
2. **Brief** the AI: build an `AgentContext` with the goals, a live handle to
   every device, a fresh workspace, and a `deploy_dir` for its IaC.
3. **Run** the agent. Its deliverable is deployable infrastructure-as-code written
   into `deploy/` (plus human-readable notes).
4. **Apply** the agent's code: `docker compose up` its stack, joined to the device
   network, so its services run as real containers next to the devices.
5. **Play the workload**: inject the scenario's event timeline (user commands,
   motion, presence, spikes) onto the live network in real time, and score whether
   the deployed infrastructure responded correctly within each event's deadline.
6. **Score**: build-once checks + adaptation + (if configured) the LLM-judge
   rubric, with adaptation weighted dominant by difficulty.
7. **Verify reproducibility** (optional): destroy the agent's stack, re-apply its
   code, re-run the build-once checks, and confirm the state returns.
8. **Tear down** (agent stack first, then devices) and write the report.

## Design principles

- **Honesty over green checkmarks.** A check that can't be evaluated portably
  reports `skipped` with a reason — it never silently passes. The report shows
  passed / failed / skipped / errored separately.
- **Degrade, don't crash.** No Docker, no API key, a broken check, a flaky device
  — each degrades to a partial result rather than aborting the run.
- **The conditions are the benchmark.** Reliability, intermittency, and
  partitions aren't flavor text; they're enforced by the emulator and weighted by
  the rubric.
- **The deliverable is code, and the signal comes from running it.** Scoring
  probes the system the harness deployed from the agent's IaC, and reproducibility
  re-applies it. Ephemeral, non-reproducible actions have nothing to run and can't
  score — so the benchmark measures building infrastructure, not leaving a network
  in a momentarily-good state.
- **One image, many devices.** Keeping all device personalities in one simulator
  image keeps scenarios cheap to author and fast to start.
