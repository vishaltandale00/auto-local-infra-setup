"""Combine automated + rubric scores into a result and render reports."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .schema import Scenario
from .scoring.automated import AutomatedScore
from .scoring.rubric import RubricScore

# How the two halves combine into the headline scenario score.
AUTOMATED_WEIGHT = 0.5
RUBRIC_WEIGHT = 0.5


@dataclass
class ScenarioResult:
    scenario_id: str
    title: str
    difficulty: str
    agent: str
    automated: AutomatedScore
    rubric: RubricScore
    workspace: str = ""
    deployed: bool | None = None       # did the AI produce a deployable stack the harness applied?
    reproducible: bool | None = None   # did re-applying the AI's code restore the state?
    reproduced_score: float | None = None

    @property
    def score(self) -> float:
        """Headline score in [0, 1].

        If the rubric is unavailable (no API key / no rubric), the automated
        score stands alone so the benchmark still produces a number.
        """
        if self.rubric.available:
            return AUTOMATED_WEIGHT * self.automated.score + RUBRIC_WEIGHT * self.rubric.score
        return self.automated.score

    def to_dict(self) -> dict:
        return {
            "scenario_id": self.scenario_id,
            "title": self.title,
            "difficulty": self.difficulty,
            "agent": self.agent,
            "workspace": self.workspace,
            "score": round(self.score, 4),
            "deployed": self.deployed,
            "reproducible": self.reproducible,
            "reproduced_score": (
                round(self.reproduced_score, 4) if self.reproduced_score is not None else None
            ),
            "automated": {
                **self.automated.summary,
                "checks": [asdict(r) for r in self.automated.results],
            },
            "rubric": {
                **self.rubric.summary,
                "overall_comment": self.rubric.overall_comment,
                "dimensions": self.rubric.dimensions,
            },
        }


@dataclass
class BenchmarkReport:
    results: list[ScenarioResult] = field(default_factory=list)

    @property
    def mean_score(self) -> float:
        if not self.results:
            return 0.0
        return sum(r.score for r in self.results) / len(self.results)

    def to_dict(self) -> dict:
        return {
            "mean_score": round(self.mean_score, 4),
            "scenario_count": len(self.results),
            "results": [r.to_dict() for r in self.results],
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent)

    def to_markdown(self) -> str:
        lines = [
            "# Local Infrastructure Benchmark — Report",
            "",
            f"**Mean score:** {self.mean_score:.3f}  ·  **Scenarios:** {len(self.results)}",
            "",
            "| Scenario | Difficulty | Agent | Deployed | Automated | Rubric | Repro | Score |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for r in self.results:
            rubric = f"{r.rubric.score:.2f}" if r.rubric.available else "n/a"
            deployed = {True: "yes", False: "no", None: "—"}[r.deployed]
            repro = {True: "yes", False: "NO", None: "—"}[r.reproducible]
            lines.append(
                f"| {r.scenario_id} | {r.difficulty} | {r.agent} | {deployed} | "
                f"{r.automated.score:.2f} | {rubric} | {repro} | **{r.score:.2f}** |"
            )
        return "\n".join(lines) + "\n"

    def write(self, out_dir: str | Path) -> tuple[Path, Path]:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        json_path = out_dir / "report.json"
        md_path = out_dir / "report.md"
        json_path.write_text(self.to_json())
        md_path.write_text(self.to_markdown())
        return json_path, md_path
