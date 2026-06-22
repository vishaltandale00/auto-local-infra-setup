# Scoring

The benchmark scores the **running system the harness deployed from the agent's
code** — not the code as text, and not anything the agent did in its own process.
The agent writes infrastructure-as-code into `deploy/`; the harness applies it
onto the device network; the checks and rubric then look at what's actually
running.

A scenario's headline score is in `[0, 1]`. There are three components:

- **build-once checks** — deterministic probes of the deployed system at rest
  (every device monitored? backups replicated? the right services reachable?).
- **adaptation** — how the deployed system handled the *live event stream*: the
  fraction of scored events it responded to correctly within their deadline.
- **rubric** — the LLM judge's design-quality score.

They combine as:

```
operational = (1 - a) * build_once + a * adaptation      (a from the table below)
score       = 0.5 * operational + 0.5 * rubric            (when the rubric runs)
score       = operational                                 (when it doesn't)
```

`a` is the **adaptation share** — made *dominant* as scenarios get harder, because
a network that throws more at the infrastructure should be judged mostly on how it
copes, not on setup (`localinfrabench/report.py`, `_ADAPTATION_SHARE`):

| difficulty | adaptation share `a` |
| --- | --- |
| trivial | 0.40 |
| easy | 0.50 |
| medium | 0.60 |
| hard | 0.70 |
| extreme | 0.75 |

If a scenario has no workload, build-once stands alone (`a` is not applied).

## Adaptation — handling the live event stream

This is the part that stops a fixed recipe from scoring perfectly. After the AI's
code is deployed, the harness **plays the scenario's workload** (`localinfrabench/
workload.py`): a timeline of events from the user (commands) and the devices
(motion, presence changes, reading spikes, …), injected in real time onto the live
network. The AI's *deployed* infrastructure — the AI itself is gone — is scored on
whether it reacted correctly in time. Each scored event declares an expectation:

| expectation kind | passes when… | read back from |
| --- | --- | --- |
| `device_command` | the infra issued a matching command to the target device within the deadline | target device `/commands` (timestamped) |
| `storage_delta` | the infra replicated the right data to the target within the deadline | target device `/storage` (timestamped) |
| `state_converges` | the target device's telemetry reached the target value (e.g. thermostat back to setpoint) | target device `/state` |
| `event_ingested` | a registered monitor/security service surfaced the event (by id, or source+type) | the AI's registered service |

`device_command` and `storage_delta` are the precise ones — they match the
recorded timestamp against the event's injection time, so a *reaction* is required,
not a coincidence. `event_ingested` and `state_converges` are checked at end-of-run
(deadline approximated). The adaptation sub-score is the weighted fraction of
scored events handled.

**Why a static solution scores ~0 here:** a monitor that lists device health never
surfaces the *event* (so `event_ingested` fails), and an agent that built no
controller issues no commands (so `device_command` / `state_converges` fail). The
reference `scripted_monitor_agent` scores adaptation ≈ 0; the `reactive_agent`,
whose deployed controller polls `/events` and reacts, scores it ≈ 1.

Two binary signals sit alongside the score in every report:

- **`deployed`** — did the agent produce a `deploy/` compose stack the harness
  could apply? An agent that emits no deployable code gets `deployed: no` and can
  only pass workspace-artifact checks (≈ the floor).
- **`reproducible`** (with `--verify-reproducible`) — the harness tears the
  agent's stack down, re-applies its code, and re-runs the checks. `reproducible`
  is true iff the re-applied automated score is at least the original. This is the
  gate that separates real infrastructure from a one-off mutation: a manual action
  has nothing to re-apply and won't reproduce.

## Automated checks (deterministic)

Each `Check` is evaluated against the **live network** (device control APIs) and
the **agent's workspace**, producing pass/fail with evidence. The automated
sub-score is the weighted pass-rate of checks that could be evaluated:

```
automated = Σ weight(passed, evaluated) / Σ weight(evaluated)
```

A `CheckResult` has a `status`:

| status | meaning | counts toward score? |
| --- | --- | --- |
| `ok` | evaluated cleanly (passed or failed) | yes |
| `skipped` | could not be evaluated portably; reason given | **no** |
| `error` | the check itself errored | no |

This is deliberate: **a check that can't run is never silently passed.** The
report shows passed / failed / skipped / errored counts separately so a high
score can't hide un-run checks.

### What each check actually does

| Check | Implementation |
| --- | --- |
| `device_reachable` | GET the device's `/health`; pass if `online` and not `down` |
| `service_present` | find a registered service whose `purpose` matches and whose URL (a container the agent deployed) answers |
| `monitors_all_devices` | find a registered monitor; fetch its URL; pass if it reports every device id |
| `data_backed_up` | compare `source` and `target` device `/storage`; pass if a blob from source is mirrored on target (i.e. the agent's deployed backup service really replicated it) |
| `artifact_exists` | glob the workspace |
| `artifact_contains` | regex-search workspace files |
| `survives_outage` | **scaffolded** — reports `skipped` (needs the chaos harness) |

The behavioural checks (`service_present`, `monitors_all_devices`,
`data_backed_up`) are the load-bearing ones — they only pass if the agent's
**deployed code** actually stands up the service / replicates the data. The
`artifact_*` checks are weaker "did the agent address this?" signals over the
workspace notes; treat them as low-weight intent hints, not proof of working
infrastructure, and lean on the behavioural checks (and the rubric) for the
real signal.

### Implemented vs. scaffolded (honest status)

- **Fully implemented and verified end-to-end:** `device_reachable`,
  `service_present`, `monitors_all_devices`, `data_backed_up`, `artifact_exists`,
  `artifact_contains`. These probe real containers and real files.
- **Scaffolded (reports `skipped`):** `survives_outage`. Driving a clean,
  portable partition/outage and re-probing is the next harness milestone; until
  then the check is visible as skipped, and the rubric's partition-tolerance
  dimension carries that weight.

## LLM-judge rubric (design quality)

Checks confirm hard constraints; the rubric judges *how well the infrastructure
serves the goals*. The judge is Claude (`claude-opus-4-8`) via the Anthropic
Python SDK, using adaptive thinking and **structured outputs** (a JSON schema)
so the verdict is always schema-valid.

The judge is shown:

- the scenario (goals, conditions, device inventory),
- the rubric dimensions,
- **what the AI built**: registered services, a snapshot of the workspace files,
  and the live device states.

It scores each dimension 0–5 with a justification. The rubric sub-score is:

```
rubric = Σ (score/5 * weight) / Σ weight
```

### Graceful degradation

`score_rubric` returns an `unavailable` verdict (and the automated score stands
alone) when:

- the `anthropic` SDK isn't installed,
- no `ANTHROPIC_API_KEY` / `ANTHROPIC_AUTH_TOKEN` is set,
- the judge call fails or the model refuses.

The reason is recorded in the report (`rubric.reason_unavailable`). This keeps
the deterministic benchmark fully runnable with no API access.

## The aggregate

`BenchmarkReport.mean_score` is the unweighted mean of per-scenario scores. For a
leaderboard you'd typically report the per-difficulty breakdown too — the report
JSON carries every scenario's score, difficulty, and per-check detail.

## Reading a report

`lib run` writes `report.md` and `report.json` under `.runs/<scenario>/`.
The JSON includes, per scenario: the headline `score`, the automated summary +
every `CheckResult` with evidence, and the rubric summary + per-dimension scores
and justifications. Use the evidence to see *why* a check passed or failed.
