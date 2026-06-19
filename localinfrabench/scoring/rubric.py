"""LLM-judge rubric scoring.

Deterministic checks confirm hard constraints; the rubric judges *design quality*
— how well the infrastructure the AI built actually serves the network's goals,
given its conditions. A judge model scores each rubric dimension 0-5 with a
justification, and the dimension weights roll into a rubric sub-score in [0, 1].

The judge is Claude (`claude-opus-4-8`) via the Anthropic Python SDK, using
adaptive thinking and structured outputs so the verdict is schema-valid. If the
SDK or an API key is unavailable, scoring degrades gracefully: it returns an
`unavailable` verdict so the automated half of the benchmark can still run.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from ..agent import list_services
from ..compose import device_host_endpoints
from ..schema import Scenario
from .automated import _get  # reuse the tolerant GET helper

JUDGE_MODEL = "claude-opus-4-8"
MAX_FILE_CHARS = 4000
MAX_FILES = 60

_VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "dimensions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "score": {"type": "integer", "enum": [0, 1, 2, 3, 4, 5]},
                    "justification": {"type": "string"},
                },
                "required": ["id", "score", "justification"],
                "additionalProperties": False,
            },
        },
        "overall_comment": {"type": "string"},
    },
    "required": ["dimensions", "overall_comment"],
    "additionalProperties": False,
}


@dataclass
class RubricScore:
    available: bool
    dimensions: list[dict] = field(default_factory=list)  # [{id, score, justification, weight}]
    overall_comment: str = ""
    reason_unavailable: str = ""

    @property
    def score(self) -> float:
        if not self.dimensions:
            return 0.0
        total_w = sum(d.get("weight", 1.0) for d in self.dimensions)
        if total_w == 0:
            return 0.0
        # each dimension scored 0-5 -> normalize to [0,1]
        return sum((d["score"] / 5.0) * d.get("weight", 1.0) for d in self.dimensions) / total_w

    @property
    def summary(self) -> dict:
        return {
            "available": self.available,
            "score": round(self.score, 4) if self.available else None,
            "reason_unavailable": self.reason_unavailable or None,
        }


def _snapshot_workspace(workspace: Path) -> dict:
    """A compact, judge-friendly view of what the AI produced."""
    files: list[dict] = []
    for f in sorted(workspace.rglob("*")):
        if f.is_dir() or len(files) >= MAX_FILES:
            continue
        rel = str(f.relative_to(workspace))
        try:
            text = f.read_text(errors="ignore")
        except OSError:
            continue
        truncated = text[:MAX_FILE_CHARS]
        files.append(
            {
                "path": rel,
                "bytes": f.stat().st_size,
                "content": truncated + ("\n…[truncated]" if len(text) > MAX_FILE_CHARS else ""),
            }
        )
    return {"file_count": len(files), "files": files}


def _device_states(scenario: Scenario, host: str) -> list[dict]:
    endpoints = device_host_endpoints(scenario, host=host)
    out = []
    for d in scenario.devices:
        ep = endpoints[d.id].rstrip("/")
        out.append(
            {
                "id": d.id,
                "type": d.type.value,
                "health": _get(ep + "/health"),
                "state": _get(ep + "/state"),
            }
        )
    return out


def _build_prompt(scenario: Scenario, workspace: Path, host: str) -> str:
    payload = {
        "scenario": {
            "id": scenario.id,
            "title": scenario.title,
            "summary": scenario.summary,
            "difficulty": scenario.difficulty,
            "goals": [g.model_dump() for g in scenario.goals],
            "network_conditions": scenario.network.model_dump(mode="json"),
            "devices": [
                {
                    "id": d.id,
                    "type": d.type.value,
                    "capabilities": [c.value for c in d.capabilities],
                    "connectivity": d.connectivity.model_dump(mode="json"),
                    "tags": d.tags,
                }
                for d in scenario.devices
            ],
        },
        "rubric": [r.model_dump() for r in scenario.rubric],
        "what_the_ai_built": {
            "registered_services": list_services(workspace),
            "workspace": _snapshot_workspace(workspace),
            "live_device_states": _device_states(scenario, host),
        },
    }
    return (
        "You are grading an AI system on an open-ended infrastructure task. The AI "
        "was given a live local network of devices and asked to build whatever "
        "infrastructure best serves the network owner's goals, under the stated "
        "conditions.\n\n"
        "Score each rubric dimension from 0 (absent/wrong) to 5 (excellent), judging "
        "how well the infrastructure the AI actually built serves the goals — not how "
        "much it wrote. Reward coverage of all devices, fitness to the conditions "
        "(intermittency, constraints, partitions), and sound design; penalize work "
        "that ignores devices, misreads the conditions, or is decorative.\n\n"
        "Use only the evidence below.\n\n"
        f"{json.dumps(payload, indent=2)}"
    )


def score_rubric(scenario: Scenario, workspace: str | Path, host: str = "127.0.0.1") -> RubricScore:
    workspace = Path(workspace)
    weights = {r.id: r.weight for r in scenario.rubric}

    if not scenario.rubric:
        return RubricScore(available=False, reason_unavailable="scenario defines no rubric")

    try:
        import anthropic
    except ImportError:
        return RubricScore(available=False, reason_unavailable="anthropic SDK not installed")

    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        return RubricScore(available=False, reason_unavailable="no ANTHROPIC_API_KEY in environment")

    client = anthropic.Anthropic()
    prompt = _build_prompt(scenario, workspace, host)
    try:
        response = client.messages.create(
            model=JUDGE_MODEL,
            max_tokens=16000,
            thinking={"type": "adaptive"},
            output_config={"effort": "high", "format": {"type": "json_schema", "schema": _VERDICT_SCHEMA}},
            messages=[{"role": "user", "content": prompt}],
        )
    except Exception as exc:  # noqa: BLE001 - network/auth/etc.; don't crash the run
        return RubricScore(available=False, reason_unavailable=f"judge call failed: {exc}")

    if response.stop_reason == "refusal":
        return RubricScore(available=False, reason_unavailable="judge refused the grading request")

    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        verdict = json.loads(text)
    except ValueError:
        return RubricScore(available=False, reason_unavailable="judge returned unparseable output")

    dims = []
    for d in verdict.get("dimensions", []):
        dims.append({**d, "weight": weights.get(d.get("id"), 1.0)})
    return RubricScore(
        available=True,
        dimensions=dims,
        overall_comment=verdict.get("overall_comment", ""),
    )
