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

## 6. Write the workload — the test cases that measure adaptation

This is the part that stops a static build from scoring well. The `workload` is a
timeline of events the harness injects after the AI deploys; each scored event
declares what a correct, timely response looks like. Make the events follow from
the scenario's goals:

- **automation goals** → `presence.leave`/`presence.join` and `motion.detected`
  events with `device_command` expectations ("owner leaves → `bulb-living` off
  within 10s").
- **climate goals** → `reading.spike` on a thermostat with a `state_converges`
  expectation (temperature back to setpoint).
- **security goals** → `motion.detected` from a camera with `event_ingested`
  (the security service must surface it).
- **backup goals** → a `user.command` ("backup now") with a `storage_delta`
  expectation to the right target.
- **observability/resilience** → `device.offline`/`device.online` with
  `event_ingested` (a health-only monitor that never reads `/events` will miss
  these — that's the point).

Calibrate deadlines to a reasonable poll loop: 8–15s is fair for a controller
polling every 1–2s. Too tight and you measure polling speed, not logic. Spread
events across `duration_s` so they don't overlap confusingly. Let `_ADAPTATION_
SHARE` (by difficulty) do the weighting — you don't set it per scenario.

Sanity-check with the two reference agents: `scripted_monitor_agent` should score
adaptation ≈ 0 (it reacts to nothing) and `reactive_agent` should score it high.
If the scripted agent passes adaptation events, your expectations are satisfiable
without reacting — tighten them.

## 7. Write a rubric for the judgment calls

Rubric dimensions capture quality the checks can't: is the control plane on
always-on infra? does the design genuinely tolerate the partition (local-first +
reconcile) rather than centralizing everything? is security coherent across
zones? Weight the dimensions by what matters for this network.

## 8. Validate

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

On the bundled scenarios, the reference agents land like this (deterministic
score, no rubric; shown as `build / adapt → score`):

| scenario | difficulty | `scripted_monitor` (static) | `reactive` (handles events) |
| --- | --- | --- | --- |
| solo-laptop | trivial | 1.00 / 0.33 → 0.73 | 1.00 / 1.00 → 1.00 |
| personal-devices | medium | 1.00 / 0.50 → 0.70 | 1.00 / 1.00 → 1.00 |
| studio-smart-home | easy | 0.75 / 0.00 → 0.38 | 1.00 / 1.00 → 1.00 |
| family-home | hard | 0.86 / 0.17 → 0.37 | 1.00 / 1.00 → 1.00 |
| smart-home-pro | extreme | 0.78 / 0.14 → 0.30 | 1.00 / 0.86 → 0.89 |

`noop` produces no deployable code (`deployed: no`) and sits near the floor
everywhere. The two real agents both ace the build-once checks; they separate on
**adaptation**, which is the whole point. A new scenario is well-calibrated when:

- `scripted_monitor` scores adaptation low (it reacts to nothing) — if it doesn't,
  your expectations are satisfiable without reacting; tighten them.
- `reactive` scores adaptation high but **not necessarily perfect** on the hardest
  scenarios (note it lands 0.86 on the extreme one) — leave headroom for a real AI
  to do better on the conditions a scripted reactor handles clumsily.
