# Writing scenarios

A scenario is one `scenarios/<dir>/scenario.yaml`. The full field reference is
[SCENARIO_SPEC.md](SCENARIO_SPEC.md); this is the how-to.

## 1. Start from a real network

Picture an actual setup and its owner's goals. The benchmark's value is coverage
of the *range* of real local networks, so aim somewhere it isn't already:

- a renter with two devices and a cloud drive,
- a maker with a Pi cluster and 3D printers,
- a small office with shared storage and a dozen laptops,
- a workshop with industrial sensors on a flaky link.

Write the `summary` as the owner would describe what they have and what they want.

## 2. List the devices honestly

Give each device a realistic `type`, `capabilities`, and `resources`. The numbers
matter — they become real container limits, and they tell the AI which devices
can host services (`compute`/`docker`), store data (`storage`), or only report
(`http_api` on a 32 MB sensor).

## 3. Make the conditions do the work

Difficulty comes from conditions, not device count. Reach for:

- `reliability < 1.0` on cameras and battery sensors,
- `intermittent: true` on phones and laptops,
- `network.packet_loss` and `latency_ms` on a whole-house basis,
- `network.partitions` to model a detached zone or a bad uplink.

A 6-device scenario with a partition and three flaky devices is harder — and more
interesting — than a 20-device scenario where everything is always up.

## 4. State goals as outcomes

Goals are what the AI builds toward. Keep them outcome-shaped and let the AI
choose the means:

- good: "All personal computers' data must be backed up to durable storage,
  surviving any single device going offline."
- avoid: "Run borgbackup on port 8200 against the NAS."

Set `priority` (`must`/`should`/`nice`) so the rubric can weight them.

## 5. Pick checks that are real and unambiguous

Checks are deterministic, so only assert things the harness can actually verify
against the live network or workspace:

- **coverage**: `monitors_all_devices` (heavy weight — it forces the AI to
  discover and track everything).
- **backups**: `data_backed_up` with concrete `source`/`target` device ids.
- **a real, deployed service exists**: `service_present` with a `purpose` keyword
  (`automation`, `security`, …). This is the strongest deterministic signal — it
  only passes if the AI's deployed code actually stands up a reachable service, so
  it's what discriminates a real solution from a half one. Prefer these on the
  harder scenarios.
- **reachability sanity**: `device_reachable` on a key always-on device.
- **design intent (weak)**: `artifact_contains` with a regex over the AI's notes.
  Use sparingly and at low weight — an agent can pass these just by echoing the
  brief, so they're "did it acknowledge X?" hints, not proof. Don't rely on them
  for discrimination; use a `service_present` or behavioural check instead.

Don't over-check. 5–9 well-chosen checks per scenario is plenty; let the rubric
carry nuance.

## 6. Write a rubric for the judgment calls

Rubric dimensions capture quality the checks can't: is the control plane on
always-on infra? does the design genuinely tolerate the partition (local-first +
reconcile) rather than centralizing everything? is security coherent across
zones? Weight the dimensions by what matters for this network.

## 7. Validate

```bash
lib validate scenarios/<dir>
lib render  scenarios/<dir>     # eyeball the generated compose + port map
```

Then run a baseline against it to sanity-check that the checks are satisfiable and
that the scores discriminate:

```bash
lib run <id> --agent baselines.noop_agent:NoopAgent              # expect low
lib run <id> --agent baselines.scripted_monitor_agent:ScriptedMonitorAgent
```

If `noop` doesn't score low or the scripted agent maxes everything out, your
checks are mis-calibrated — tighten them.

## Calibration sanity check

On the bundled scenarios, the reference agents land (automated-only, no rubric):

| scenario | difficulty | `noop` | `scripted_monitor` |
| --- | --- | --- | --- |
| solo-laptop | trivial | 0.33 | 1.00 |
| personal-devices | medium | low | 1.00 |
| studio-smart-home | easy | low | 0.75 |
| family-home | hard | low | 0.86 |
| smart-home-pro | extreme | low | 0.78 |

`noop` produces no deployable code (`deployed: no`) and sits near the floor
everywhere. The scripted baseline aces the simple monitor/backup scenarios and
drops on the ones that need an automation controller, a security service, or
partition-tolerance — work it doesn't build. A new scenario should preserve that
shape: `noop` near the floor, the scripted baseline good-but-not-perfect as
difficulty rises (via `service_present` checks for the harder capabilities), and
headroom for a real AI on the open-ended and rubric-graded parts.
