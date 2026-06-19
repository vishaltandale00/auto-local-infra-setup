"""Load and validate scenarios from disk."""

from __future__ import annotations

from pathlib import Path

import yaml

from .schema import Scenario

SCENARIOS_DIR = Path(__file__).resolve().parent.parent / "scenarios"


def load_scenario(path: str | Path) -> Scenario:
    """Load a single scenario from a `scenario.yaml` file or its directory."""
    p = Path(path)
    if p.is_dir():
        p = p / "scenario.yaml"
    if not p.exists():
        raise FileNotFoundError(f"no scenario at {p}")
    data = yaml.safe_load(p.read_text())
    return Scenario.model_validate(data)


def discover_scenarios(root: str | Path | None = None) -> dict[str, Path]:
    """Map scenario id -> path to its scenario.yaml under `root`."""
    root = Path(root) if root else SCENARIOS_DIR
    found: dict[str, Path] = {}
    for yaml_path in sorted(root.glob("*/scenario.yaml")):
        try:
            scenario = load_scenario(yaml_path)
        except Exception:  # noqa: BLE001 - surfaced by `validate`, skip here
            continue
        found[scenario.id] = yaml_path
    return found


def resolve_scenario(ref: str) -> Scenario:
    """Resolve a scenario by id, directory name, or path."""
    p = Path(ref)
    if p.exists():
        return load_scenario(p)
    catalog = discover_scenarios()
    if ref in catalog:
        return load_scenario(catalog[ref])
    # try directory-name match (e.g. "02-personal-devices")
    candidate = SCENARIOS_DIR / ref / "scenario.yaml"
    if candidate.exists():
        return load_scenario(candidate)
    raise KeyError(
        f"scenario {ref!r} not found. Known ids: {', '.join(sorted(catalog)) or '(none)'}"
    )
