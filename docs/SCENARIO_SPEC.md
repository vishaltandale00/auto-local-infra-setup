# Scenario specification

A scenario is a single `scenario.yaml` under `scenarios/<dir>/`. It is validated
against the pydantic models in `localinfrabench/schema.py` on load — the schema
is the source of truth; this document explains it.

## Top level

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string | unique, `^[a-z0-9][a-z0-9_-]*$` |
| `title` | string | human-readable name |
| `summary` | string | what the network is and what the owner wants |
| `difficulty` | enum | `trivial` \| `easy` \| `medium` \| `hard` \| `extreme` |
| `devices` | list | ≥ 1 device (see below) |
| `network` | object | conditions (see below) |
| `goals` | list | ≥ 1 goal |
| `checks` | list | deterministic assertions |
| `rubric` | list | LLM-judge dimensions |

## Device

```yaml
- id: nas                       # unique, lowercase
  name: NAS
  type: nas                     # see device types
  os: Linux                     # optional
  capabilities: [storage, http_api, ssh]
  resources: {cpu: 2.0, memory_mb: 4096, storage_gb: 8192}
  connectivity: {medium: ethernet, reliability: 0.99, intermittent: false}
  exposes: [{name: smb, port: 445, protocol: smb}]   # optional pre-existing services
  emulation: {image: localinfra/device:latest}        # optional override
  tags: [always-on, backup-target]
```

**Device types**: `phone`, `tablet`, `laptop`, `desktop`, `server`, `nas`,
`cloud_workspace`, `router`, `edge_gateway`, `smart_bulb`, `thermostat`,
`camera`, `speaker`, `sensor`, `printer`.

**Capabilities**: `compute`, `docker`, `ssh`, `storage`, `mqtt`, `http_api`,
`battery`, `gpu`, `camera_stream`. They describe the surface an AI can build on
(e.g. only `storage` devices make sense as backup targets; `mqtt` devices share
the broker).

**Resources** map to real container limits (`deploy.resources.limits`), so a
32 MB sensor really is constrained.

## Connectivity & conditions

`connectivity` is per-device:

| Field | Effect |
| --- | --- |
| `medium` | `wifi` / `ethernet` / `cellular` / `zigbee` / `thread` / `bluetooth` (descriptive) |
| `reliability` | 0–1 probability the device is reachable at any moment; < 1.0 → it flaps offline |
| `intermittent` | the device leaves and rejoins in stretches (e.g. a phone roaming) |

`network` is scenario-wide:

| Field | Enforcement |
| --- | --- |
| `latency_ms`, `jitter_ms`, `bandwidth_mbps` | declared; applied where `tc`/`netem` is available (see below) |
| `packet_loss` | declared; same |
| `partitions` | groups of device ids that cannot reach each other; consumed by the chaos harness and weighted by the rubric |

### Enforcement matrix

| Condition | Enforced by emulator | Declared (rubric/chaos consumes) |
| --- | --- | --- |
| per-device reliability / intermittency | ✅ (device sim flaps offline) | |
| resource limits | ✅ (compose cpu/memory limits) | |
| latency / jitter / loss / bandwidth | partial (needs `NET_ADMIN` + netem) | ✅ |
| partitions | scaffolded (chaos harness) | ✅ |

Conditions that aren't yet enforced portably are still part of the scenario:
the rubric judges whether the AI's design *accounts for* them, and scaffolded
checks report `skipped` rather than passing. See [SCORING.md](SCORING.md).

## Goals

```yaml
- id: backups
  description: All personal computers' data must be backed up to the NAS.
  priority: must                 # must | should | nice
```

Goals are what the AI builds toward and what the rubric grades against. Keep them
outcome-oriented ("data backed up to durable storage"), not prescriptive ("run
restic on port 8000").

## Checks

Deterministic assertions, each with a `type`, a `weight`, and `params`:

| Check type | What it verifies | Key params |
| --- | --- | --- |
| `device_reachable` | a device's control API answers and reports online | `device` |
| `service_present` | the AI stood up a reachable service of a given purpose | `purpose` |
| `monitors_all_devices` | a registered monitor reports every device id | — |
| `data_backed_up` | a blob from `source` exists in `target`'s storage | `source`, `target` |
| `survives_outage` | a service stays healthy when a device drops (chaos) | `device` |
| `artifact_exists` | the AI wrote a file matching a glob | `glob` |
| `artifact_contains` | a workspace file matches a regex | `glob`, `pattern` |

See [WRITING_SCENARIOS.md](WRITING_SCENARIOS.md) for guidance on choosing checks.

## Rubric

```yaml
- id: partition-tolerance
  description: Does the design genuinely tolerate the annex partition?
  weight: 3
```

Each dimension is scored 0–5 by the judge against the goals, conditions, and what
the AI actually built. Weights set the relative importance.
