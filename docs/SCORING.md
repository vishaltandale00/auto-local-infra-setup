# Scoring

The benchmark scores the **running system the harness deployed from the agent's
code** — not the code as text, and not anything the agent did in its own process.
The agent writes infrastructure-as-code into `deploy/`; the harness applies it
onto the device network; the checks and rubric then look at what's actually
running.

A scenario's headline score is in `[0, 1]` and combines two halves:

```
score = 0.5 * automated + 0.5 * rubric        (when the rubric is available)
score = automated                             (when it isn't)
```

The split is in `localinfrabench/report.py` (`AUTOMATED_WEIGHT` / `RUBRIC_WEIGHT`).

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
