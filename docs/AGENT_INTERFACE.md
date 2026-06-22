# Agent interface

The AI system under test plugs in through one small contract. The harness brings
the network up and hands the agent a brief plus a live handle to every device.
The agent's job is to **produce deployable infrastructure-as-code**; the harness
then applies that code onto the device network, tests the running result, and
re-applies it to check reproducibility.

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
    devices: list[DeviceHandle]  # one per device, with live endpoints
    workspace: Path              # write notes/artifacts here
    deploy_dir: Path             # write your DEPLOYABLE IaC here (harness applies it)
    bench_network: str           # external docker network the devices sit on
    mqtt: str | None             # "host:port" of the shared broker, if any
```

The network is **live**: after you deploy, the harness plays a stream of events
(user commands, motion, presence changes, reading spikes) and scores whether your
deployed services react in time (see the Adaptation section in
[SCORING.md](SCORING.md)). Your infrastructure should poll each device's `/events`
and respond via `/command` and `/storage`.

Each `DeviceHandle` carries `id`, `name`, `type`, `capabilities`, `tags`, and two
addresses for the device's control API:

- `endpoint` — host-reachable (e.g. `http://127.0.0.1:18000`), for analysis your
  agent does directly.
- `internal_endpoint` — in-network (e.g. `http://laptop:8080`), what your
  **deployed** services use to reach the device by hostname.

The device control API (same on every device):

| method | path | purpose |
| --- | --- | --- |
| GET | `/meta` `/health` `/state` `/storage` | profile, reachability, telemetry, stored blobs |
| GET | `/events` | the device's event log — **poll this** to see what's happening |
| GET | `/commands` | commands issued to the device (also how the scorer checks you reacted) |
| POST | `/command` | issue a command, e.g. `{"command":"off"}`, `{"command":"setpoint","value":21.5}` |
| POST | `/storage` | store/replicate a blob `{"key","origin","size"}` |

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

Your work has to be **deployable code the harness can apply**, plus pointers so
the scorer can find your running services:

1. **Infrastructure-as-code** — write your deployable infrastructure under
   `ctx.deploy_dir`. At minimum a `docker-compose.yml` whose services attach to
   the **external** network named in `ctx.bench_network`, so they run as real
   containers next to the devices and reach them at their `internal_endpoint`
   (`http://<device-id>:8080`). The harness runs `docker compose up` on it. Put
   any scripts/configs your services need alongside it (mount them in).

   ```yaml
   # ctx.deploy_dir/docker-compose.yml
   services:
     fleet-monitor:
       image: python:3.12-slim
       command: ["python", "-u", "/srv/monitor.py"]
       environment: { DEVICES: "laptop,nas,phone", PORT: "9000" }
       volumes: ["./monitor.py:/srv/monitor.py:ro"]
       ports: ["54321:9000"]          # publish so the harness can probe it
       networks: [bench]
   networks:
     bench: { external: true, name: "<ctx.bench_network>" }
   ```

2. **Registered services** — for each service you want verified, publish a host
   port and register it by writing `ctx.workspace/services/<name>.json` with a
   **host-reachable** URL:

   ```json
   {
     "name": "fleet-monitor",
     "url": "http://127.0.0.1:54321/",
     "purpose": "monitor all devices: health + telemetry",
     "covers": ["laptop", "nas", "phone", ...]
   }
   ```

   The `service_present` / `monitors_all_devices` checks fetch the `url`. A
   `service_present` check matches on the `purpose` keyword (e.g. `automation`,
   `security`, `monitor`). A monitor passes `monitors_all_devices` when its
   endpoint reports every device id (the scorer pulls ids out of arbitrary JSON,
   so report them however you like).

3. **Notes** — leave a human-readable `ARCHITECTURE.md` (or similar) under
   `ctx.workspace`; the rubric judge reads it.

## Where your services run — and reproducibility

Your services run as **real containers the harness deploys** from your code, on
the device network. Nothing runs in the agent process — if you start a thread in
`run()`, it dies when `run()` returns and won't be there at scoring time. That's
deliberate: with `--verify-reproducible`, the harness tears your stack down,
re-applies your code, and confirms the state returns. Only genuine, re-runnable
infrastructure survives that. `baselines/scripted_monitor_agent.py` is the
reference: it writes `monitor.py`, `backup.py`, and a `docker-compose.yml` into
`deploy/` — that compose file is the deliverable the harness applies.

## Wiring in a real agent

The contract is intentionally thin so you can adapt any agent:

- **A coding/agentic LLM** (e.g. a Claude-driven agent): pass `ctx.to_brief()` as
  the task, give it shell/file tools scoped to `ctx.workspace`, and let it write
  its infrastructure-as-code into `deploy/`. The brief already specifies the IaC
  deliverable, the device API, the bench network, and the registration convention.
- **A managed agent**: mount `ctx.workspace`, hand it the brief, and let it commit
  its compose/scripts to `deploy/`; the harness applies them.
- **A human baseline**: implement `run` to pause, let a person author the IaC in
  `deploy/`, then return.

Two reference agents bracket the range: `scripted_monitor_agent` builds static
monitoring + backup (handles the event stream poorly — adaptation ≈ 0), and
`reactive_agent` deploys a controller that polls `/events` and reacts (adaptation
≈ 1). Read `baselines/reactive_agent.py` for the reference reaction loop.

The harness — not your agent — runs `docker compose up` on `deploy/`, so the
agent doesn't need Docker access itself; it just has to produce correct code.
Keep secrets out of the workspace — the rubric judge reads it.
