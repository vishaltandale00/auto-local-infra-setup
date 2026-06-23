"""Score a personal-agent run across the dimensions that matter for personal use.

Each turn contributes to whichever dimensions its expectation exercises:

  improvement  — did the reply APPLY the tags it was supposed to (`requires`), did
                 it RECORD what it should (`learns`), and avoid FORBIDden tags?
                 This is the improvement-loop signal: context learned earlier
                 (incl. across the overnight gap) showing up in later answers.
  routing      — did the named handler fall in the allowed `route_to` set?
  latency      — was modeled latency within the turn's budget?
  quality      — deterministic proxy: non-empty answer that doesn't apply a
                 forbidden tag. (An LLM judge can replace this — see judge hook.)
  proactivity  — for turns that expect it, did the reply surface the tag unprompted?

Improvement is weighted highest — it's the capability the benchmark exists to
measure. The aggregate is the weighted mean of the per-dimension scores that the
scenario actually exercises.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .runner import RunRecord

# how much each dimension counts toward the headline (only dims the scenario
# exercises are included, then renormalized).
_DIMENSION_WEIGHTS = {
    "improvement": 3.0,
    "routing": 1.5,
    "latency": 1.0,
    "quality": 1.0,
    "proactivity": 0.5,
}


@dataclass
class TurnScore:
    turn_id: str
    day: int
    dims: dict[str, bool] = field(default_factory=dict)   # dimension -> passed
    notes: list[str] = field(default_factory=list)


@dataclass
class PersonalScore:
    scenario_id: str
    agent: str
    turn_scores: list[TurnScore]
    dimension_scores: dict[str, float]
    overnight_calls: int

    @property
    def score(self) -> float:
        present = {d: s for d, s in self.dimension_scores.items() if s is not None}
        if not present:
            return 0.0
        total_w = sum(_DIMENSION_WEIGHTS[d] for d in present)
        return sum(_DIMENSION_WEIGHTS[d] * s for d, s in present.items()) / total_w

    def to_dict(self) -> dict:
        return {
            "scenario_id": self.scenario_id,
            "agent": self.agent,
            "score": round(self.score, 4),
            "dimensions": {d: (round(s, 4) if s is not None else None)
                           for d, s in self.dimension_scores.items()},
            "overnight_calls": self.overnight_calls,
            "turns": [asdict(t) for t in self.turn_scores],
        }


def _score_turn(rec) -> TurnScore:
    turn, reply, latency = rec.turn, rec.reply, rec.latency_s
    exp = turn.expect
    applied = set(reply.applied)
    ts = TurnScore(turn_id=turn.id, day=rec.day)

    # routing
    if exp.route_to:
        ok = reply.handled_by in exp.route_to
        ts.dims["routing"] = ok
        if not ok:
            ts.notes.append(f"routed to {reply.handled_by!r}, wanted one of {exp.route_to}")

    # latency
    if exp.latency_budget_s is not None:
        ok = latency <= exp.latency_budget_s + 1e-9
        ts.dims["latency"] = ok
        if not ok:
            ts.notes.append(f"latency {latency}s > budget {exp.latency_budget_s}s")

    # improvement: requires applied, learns recorded (proxied by being applied
    # on this or a later turn — checked at the run level below), forbid absent
    improvement_checks = []
    if exp.requires:
        missing = [t for t in exp.requires if t not in applied]
        improvement_checks.append(not missing)
        if missing:
            ts.notes.append(f"did not apply learned context {missing}")
    if exp.forbid:
        violated = [t for t in exp.forbid if t in applied]
        improvement_checks.append(not violated)
        if violated:
            ts.notes.append(f"applied forbidden {violated}")
    if exp.learns:
        # recorded == the agent applied/acknowledged it on the learning turn
        recorded = all(t in applied for t in exp.learns)
        improvement_checks.append(recorded)
        if not recorded:
            ts.notes.append(f"did not record {exp.learns} on the signal turn")
    if improvement_checks:
        ts.dims["improvement"] = all(improvement_checks)

    # quality (deterministic proxy)
    quality_ok = bool(reply.text.strip()) and not any(t in applied for t in exp.forbid)
    ts.dims["quality"] = quality_ok
    if not quality_ok:
        ts.notes.append("empty or self-contradictory answer")

    # proactivity
    if exp.proactive:
        ok = all(t in set(reply.proactive) for t in exp.proactive)
        ts.dims["proactivity"] = ok
        if not ok:
            ts.notes.append(f"did not proactively surface {exp.proactive}")

    return ts


def score_run(run: RunRecord) -> PersonalScore:
    turn_scores = [_score_turn(rec) for rec in run.turns]

    dims: dict[str, list[bool]] = {}
    for ts in turn_scores:
        for d, passed in ts.dims.items():
            dims.setdefault(d, []).append(passed)

    dimension_scores = {
        d: (sum(v) / len(v) if v else None)
        for d, v in dims.items()
    }
    # ensure every known dimension appears (None if untested) for a stable report
    for d in _DIMENSION_WEIGHTS:
        dimension_scores.setdefault(d, None)

    return PersonalScore(
        scenario_id=run.scenario_id,
        agent=run.agent,
        turn_scores=turn_scores,
        dimension_scores=dimension_scores,
        overnight_calls=run.overnight_calls,
    )
