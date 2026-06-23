"""Personal-agent track: evaluate an agent serving one person across their devices.

The user fires tasks from their phone; the agent answers, routes work to the right
device, and — crucially — learns from the stream (signal-gated in session, plus an
overnight batch) and applies it to later tasks. Scored on improvement, routing,
latency, quality, and proactivity. A logical simulation (no containers).
"""

from __future__ import annotations

from pathlib import Path

import yaml

from .schema import PersonalScenario

SCENARIOS_DIR = Path(__file__).resolve().parent.parent.parent / "personal_scenarios"


def load_personal_scenario(path: str | Path) -> PersonalScenario:
    p = Path(path)
    if p.is_dir():
        p = p / "scenario.yaml"
    if not p.exists():
        raise FileNotFoundError(f"no personal scenario at {p}")
    return PersonalScenario.model_validate(yaml.safe_load(p.read_text()))


def discover_personal_scenarios(root: str | Path | None = None) -> dict[str, Path]:
    root = Path(root) if root else SCENARIOS_DIR
    found: dict[str, Path] = {}
    if not root.exists():
        return found
    for yaml_path in sorted(root.glob("*/scenario.yaml")):
        try:
            sc = load_personal_scenario(yaml_path)
        except Exception:  # noqa: BLE001
            continue
        found[sc.id] = yaml_path
    return found


def resolve_personal_scenario(ref: str) -> PersonalScenario:
    p = Path(ref)
    if p.exists():
        return load_personal_scenario(p)
    catalog = discover_personal_scenarios()
    if ref in catalog:
        return load_personal_scenario(catalog[ref])
    candidate = SCENARIOS_DIR / ref / "scenario.yaml"
    if candidate.exists():
        return load_personal_scenario(candidate)
    raise KeyError(
        f"personal scenario {ref!r} not found. Known: {', '.join(sorted(catalog)) or '(none)'}"
    )


__all__ = [
    "PersonalScenario",
    "load_personal_scenario",
    "discover_personal_scenarios",
    "resolve_personal_scenario",
]
