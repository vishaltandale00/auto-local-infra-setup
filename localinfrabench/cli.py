"""Command-line interface for the local-infra benchmark.

    lib list                          list scenarios
    lib validate <scenario>           validate a scenario's schema
    lib render <scenario>             write its docker-compose.yml
    lib up <scenario>                 start the emulated network
    lib down <scenario>               tear it down
    lib run <scenario> --agent REF    full pipeline: up -> agent -> score -> down
    lib score <scenario> --workspace  score an existing workspace against a live net
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from . import __version__
from .agent import build_context, load_agent
from .compose import device_host_endpoints, write_compose
from .loader import discover_scenarios, load_scenario, resolve_scenario
from .network import (
    apply_agent_stack,
    compose_down,
    compose_up,
    destroy_agent_stack,
    run_dir,
    wait_for_devices,
    wait_for_services,
)
from .report import BenchmarkReport, ScenarioResult
from .scoring.adaptation import score_adaptation
from .scoring.automated import run_checks
from .scoring.rubric import score_rubric
from .workload import play_workload


def _print(msg: str = "") -> None:
    print(msg, file=sys.stdout, flush=True)


def cmd_list(args: argparse.Namespace) -> int:
    catalog = discover_scenarios(args.dir)
    if not catalog:
        _print("No scenarios found.")
        return 0
    for sid, path in catalog.items():
        sc = load_scenario(path)
        _print(f"{sid:24s} [{sc.difficulty:7s}] {len(sc.devices):2d} devices — {sc.title}")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    sc = resolve_scenario(args.scenario)
    _print(f"OK  {sc.id}: {len(sc.devices)} devices, {len(sc.goals)} goals, "
           f"{len(sc.checks)} checks, {len(sc.rubric)} rubric dimensions")
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    sc = resolve_scenario(args.scenario)
    out = run_dir(sc)
    path = write_compose(sc, out)
    _print(f"wrote {path}")
    for dev, ep in device_host_endpoints(sc).items():
        _print(f"  {dev:20s} -> {ep}")
    return 0


def cmd_up(args: argparse.Namespace) -> int:
    sc = resolve_scenario(args.scenario)
    _print(f"starting {sc.id} ({len(sc.devices)} devices)…")
    compose_up(sc)
    ready = wait_for_devices(sc, timeout=args.timeout)
    for dev, ok in ready.items():
        _print(f"  {dev:20s} {'ready' if ok else 'not ready'}")
    return 0


def cmd_down(args: argparse.Namespace) -> int:
    sc = resolve_scenario(args.scenario)
    compose_down(sc)
    _print(f"stopped {sc.id}")
    return 0


def _score_scenario(sc, workspace: Path, agent_name: str) -> ScenarioResult:
    automated = run_checks(sc, workspace)
    rubric = score_rubric(sc, workspace)
    return ScenarioResult(
        scenario_id=sc.id, title=sc.title, difficulty=sc.difficulty,
        agent=agent_name, automated=automated, rubric=rubric, workspace=str(workspace),
    )


def cmd_score(args: argparse.Namespace) -> int:
    sc = resolve_scenario(args.scenario)
    workspace = Path(args.workspace)
    if not workspace.exists():
        _print(f"workspace {workspace} does not exist")
        return 2
    result = _score_scenario(sc, workspace, args.agent_name)
    report = BenchmarkReport([result])
    _print(report.to_markdown())
    if args.json:
        Path(args.json).write_text(report.to_json())
        _print(f"wrote {args.json}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    sc = resolve_scenario(args.scenario)
    agent = load_agent(args.agent)
    workspace = Path(args.workspace) if args.workspace else run_dir(sc) / "workspace"
    # Start from a clean slate so stale artifacts from a prior run can't leak in
    # (e.g. a previous agent's deploy/ stack getting applied for this one).
    if workspace.exists():
        shutil.rmtree(workspace)
    workspace.mkdir(parents=True, exist_ok=True)

    _print(f"== {sc.id}: {sc.title} ==")
    _print(f"starting network ({len(sc.devices)} devices)…")
    compose_up(sc)
    deployed = False
    try:
        ready = wait_for_devices(sc, timeout=args.timeout)
        _print(f"{sum(ready.values())}/{len(ready)} devices reachable")

        # 1. The AI produces deployable infrastructure-as-code.
        ctx = build_context(sc, workspace)
        _print(f"handing scenario to agent {agent.name!r}…")
        agent.run(ctx)

        # 2. The harness APPLIES that code in the sandbox (joined to the device network).
        _print("applying the agent's infrastructure-as-code…")
        deployed = apply_agent_stack(sc, workspace)
        if deployed:
            wait_for_services(workspace, timeout=args.timeout)
        else:
            _print("  (agent produced no deploy/docker-compose.yml — nothing to apply)")

        # 3. Play the live event stream and score how the deployed infra copes.
        adaptation = None
        if sc.workload.events:
            n_expected = sum(1 for e in sc.workload.events if e.expect)
            _print(f"playing workload: {len(sc.workload.events)} events over "
                   f"{sc.workload.duration_s:.0f}s ({n_expected} scored)…")
            run = play_workload(sc, on_event=lambda e: _print(f"  → {e.type} ({e.source})"))
            adaptation = score_adaptation(sc, run, workspace)

        # 4. Score the (now post-workload) build-once state + rubric.
        _print("scoring…")
        result = _score_scenario(sc, workspace, agent.name)
        result.adaptation = adaptation
        result.deployed = deployed

        # 4. Reproducibility gate: re-apply the same code, confirm the state returns.
        if args.verify_reproducible and deployed:
            _print("verifying reproducibility (re-applying the agent's code)…")
            destroy_agent_stack(sc, workspace)
            apply_agent_stack(sc, workspace)
            wait_for_services(workspace, timeout=args.timeout)
            reproduced = run_checks(sc, workspace)
            result.reproduced_score = reproduced.score
            # Reproducible if re-applying restores at least the original automated score.
            result.reproducible = reproduced.score >= result.automated.score - 1e-9
            _print(f"  re-applied automated score: {reproduced.score:.2f} "
                   f"(reproducible={result.reproducible})")
    finally:
        destroy_agent_stack(sc, workspace)
        if not args.keep_up:
            _print("tearing down network…")
            compose_down(sc)

    report = BenchmarkReport([result])
    out_dir = run_dir(sc)
    json_path, md_path = report.write(out_dir)
    _print()
    _print(report.to_markdown())
    _print(f"reports: {md_path}  {json_path}")
    return 0


def cmd_chat(args: argparse.Namespace) -> int:
    """Personal-agent track: play a task stream at an agent and score how it adapts."""
    from .personal import discover_personal_scenarios, resolve_personal_scenario
    from .personal.agent import load_personal_agent
    from .personal.runner import play
    from .personal.scoring import score_run

    if args.scenario == "list":
        catalog = discover_personal_scenarios()
        for sid, path in catalog.items():
            sc = resolve_personal_scenario(path)
            n_turns = sum(len(d.turns) for d in sc.days)
            _print(f"{sid:20s} [{sc.difficulty:7s}] {len(sc.days)} days, {n_turns} turns — {sc.title}")
        return 0

    sc = resolve_personal_scenario(args.scenario)
    agent = load_personal_agent(args.agent)
    run = play(sc, agent)
    result = score_run(run)

    _print(f"== {sc.id}: {sc.title} ==  agent={agent.name!r}")
    if args.verbose:
        for ts in result.turn_scores:
            dims = "  ".join(f"{d}={'✓' if ok else '✗'}" for d, ok in ts.dims.items())
            _print(f"  [d{ts.day}] {ts.turn_id:14s} {dims}")
            for note in ts.notes:
                _print(f"        - {note}")
    _print()
    dims = result.dimension_scores
    order = ["improvement", "routing", "latency", "quality", "proactivity"]
    _print("dimension scores:")
    for d in order:
        s = dims.get(d)
        _print(f"  {d:12s} {'n/a' if s is None else f'{s:.2f}'}")
    _print(f"\noverall: {result.score:.3f}   (overnight jobs: {result.overnight_calls})")
    if args.json:
        Path(args.json).write_text(json.dumps(result.to_dict(), indent=2))
        _print(f"wrote {args.json}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="lib", description="Local Infrastructure Benchmark")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("list", help="list scenarios")
    sp.add_argument("--dir", default=None, help="scenarios directory")
    sp.set_defaults(func=cmd_list)

    sp = sub.add_parser("validate", help="validate a scenario")
    sp.add_argument("scenario")
    sp.set_defaults(func=cmd_validate)

    sp = sub.add_parser("render", help="write docker-compose.yml for a scenario")
    sp.add_argument("scenario")
    sp.set_defaults(func=cmd_render)

    sp = sub.add_parser("up", help="start a scenario's emulated network")
    sp.add_argument("scenario")
    sp.add_argument("--timeout", type=float, default=60.0)
    sp.set_defaults(func=cmd_up)

    sp = sub.add_parser("down", help="stop a scenario's network")
    sp.add_argument("scenario")
    sp.set_defaults(func=cmd_down)

    sp = sub.add_parser("run", help="full pipeline: up -> agent -> score -> down")
    sp.add_argument("scenario")
    sp.add_argument("--agent", required=True, help="agent ref, e.g. baselines.scripted_monitor_agent:Agent")
    sp.add_argument("--workspace", default=None, help="where the agent writes output")
    sp.add_argument("--timeout", type=float, default=60.0)
    sp.add_argument("--keep-up", action="store_true", help="don't tear the network down")
    sp.add_argument("--verify-reproducible", action="store_true",
                    help="re-apply the agent's code and confirm the state returns")
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("score", help="score an existing workspace against a live network")
    sp.add_argument("scenario")
    sp.add_argument("--workspace", required=True)
    sp.add_argument("--agent-name", default="unknown")
    sp.add_argument("--json", default=None, help="also write a JSON report here")
    sp.set_defaults(func=cmd_score)

    sp = sub.add_parser("chat", help="personal-agent track: score how an agent adapts to a task stream")
    sp.add_argument("scenario", help="personal scenario id, or 'list'")
    sp.add_argument("--agent", default="baselines.personal.personal_agent:PersonalAgentBaseline")
    sp.add_argument("--verbose", "-v", action="store_true", help="per-turn dimension breakdown")
    sp.add_argument("--json", default=None, help="write a JSON report here")
    sp.set_defaults(func=cmd_chat)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (KeyError, FileNotFoundError, RuntimeError, ValueError) as exc:
        _print(f"error: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
