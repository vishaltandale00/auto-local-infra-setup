# Agent interface

The AI system under test plugs in through one small contract. The harness brings
the network up, hands the agent a brief plus a live handle to every device, and
the agent builds whatever infrastructure serves the goals.

## The contract

```python
from localinfrabench.agent import Agent, AgentContext

class MyAgent(Agent):
    name = "my-agent"

    def run(self, ctx: AgentContext) -> None:
        # build infrastructure here
        ...
```

Run it:

```bash
lib run family-home --agent my_module:MyAgent
```

`--agent` accepts `module:Class`, `module:instance`, or `module:callable`
(a bare `def run(ctx): ...` is wrapped automatically).

## What you're given — `AgentContext`

```python
@dataclass
class AgentContext:
    scenario_id: str
    title: str
    summary: str
    goals: list[dict]            # [{id, description, priority}, ...]
    devices: list[DeviceHandle]  # one per device, with a live endpoint
    workspace: Path              # write all your output here
    mqtt: str | None             # "host:port" of the shared broker, if any
```

Each `DeviceHandle` carries `id`, `name`, `type`, `capabilities`, `tags`, and an
`endpoint` — the base URL of that device's control API, reachable from where your
agent runs.

`ctx.to_brief()` returns a JSON-serializable version of all of this (handy for
prompting an LLM-based agent).

## The device control API

Every device answers the same API at its `endpoint`:

| Method | Path | Returns |
| --- | --- | --- |
| GET | `/meta` | the device profile (type, capabilities, resources, tags) |
| GET | `/health` | `{status, online, uptime_s}` |
| GET | `/state` | device-type-specific telemetry |
| GET | `/storage` | `{"blobs": [{key, origin, size, ts}]}` |
| POST | `/storage` | store a blob `{key, origin?, size?, data?}` |

A device may be **offline** (per its reliability/intermittency) — `/health` still
answers with `online: false`; other endpoints return `503`. Your infrastructure
should expect that.

## How you express what you built

The scorer inspects two things, so make your work visible in both:

1. **Artifacts** — write configs, scripts, IaC, and notes anywhere under
   `ctx.workspace`. (`artifact_exists` / `artifact_contains` checks and the rubric
   read these.)

2. **Registered services** — if you stand up a service (a monitor, an automation
   controller, a backup coordinator), register it by writing
   `ctx.workspace/services/<name>.json`:

   ```json
   {
     "name": "fleet-monitor",
     "url": "http://127.0.0.1:54321/",
     "purpose": "monitor all devices: health + telemetry",
     "covers": ["laptop", "nas", "phone", ...]
   }
   ```

   The `service_present` and `monitors_all_devices` checks fetch the `url`. A
   monitor passes `monitors_all_devices` when its endpoint reports every device id
   in the scenario (the scorer pulls ids out of arbitrary JSON shapes, so report
   them however you like).

## Where your service runs

For the in-process `lib run` path, a service you launch on a background thread
stays alive through scoring (same process). If your agent runs out-of-process or
deploys onto a device container, just make sure the registered `url` is reachable
from the host at scoring time. `baselines/scripted_monitor_agent.py` shows the
simplest version: a stdlib HTTP server on a free port, registered by URL.

## Wiring in a real agent

The contract is intentionally thin so you can adapt any agent:

- **A coding/agentic LLM** (e.g. a Claude-driven agent): pass `ctx.to_brief()` as
  the task, give it shell/file tools scoped to `ctx.workspace`, and let it build.
  The brief already tells it the device API and the service-registration
  convention.
- **A managed agent**: mount `ctx.workspace`, hand it the brief, and have the
  orchestrator proxy device calls if needed.
- **A human baseline**: implement `run` to pause, let a person build in the
  workspace, then return.

Keep secrets out of the workspace — the rubric judge reads it.
