import pytest

from baselines.personal.forgetful_agent import ForgetfulAgent
from baselines.personal.personal_agent import PersonalAgentBaseline
from localinfrabench.personal import resolve_personal_scenario
from localinfrabench.personal.agent import modeled_latency
from localinfrabench.personal.runner import play
from localinfrabench.personal.scoring import score_run
from localinfrabench.personal.schema import (
    Day,
    PersonalDevice,
    PersonalScenario,
    Turn,
)


def _run(agent_cls):
    sc = resolve_personal_scenario("day-in-the-life")
    return score_run(play(sc, agent_cls()))


def test_scenario_loads():
    sc = resolve_personal_scenario("day-in-the-life")
    assert sc.id == "day-in-the-life"
    assert len(sc.days) == 2


def test_unknown_device_reference_rejected():
    with pytest.raises(ValueError):
        PersonalScenario(
            id="t", title="t", summary="s",
            devices=[PersonalDevice(id="phone", name="P")],
            days=[Day(day=1, turns=[
                Turn(id="x", **{"from": "ghost"}, text="hi")
            ])],
        )


def test_forgetful_is_the_floor():
    r = _run(ForgetfulAgent)
    # never learns -> improvement zero; never proactive
    assert r.dimension_scores["improvement"] == 0.0
    assert r.dimension_scores["proactivity"] == 0.0
    # leaves heavy/action tasks on the phone -> some routing/latency failures
    assert r.dimension_scores["routing"] < 1.0
    assert r.dimension_scores["latency"] < 1.0


def test_personal_beats_forgetful_substantially():
    p = _run(PersonalAgentBaseline)
    f = _run(ForgetfulAgent)
    assert p.score > f.score + 0.3


def test_personal_carries_preference_across_overnight():
    # day-2 lunch requires a preference learned on day 1 — only passes if the
    # overnight consolidation kept it.
    p = _run(PersonalAgentBaseline)
    d2_lunch = next(t for t in p.turn_scores if t.turn_id == "d2-lunch")
    assert d2_lunch.dims.get("improvement") is True


def test_belief_revision_is_headroom_even_for_the_strong_baseline():
    # the strong baseline never retracts a stale preference -> it must miss the
    # belief-revision turn, so its improvement score is < 1.0 (real headroom).
    p = _run(PersonalAgentBaseline)
    d2_book = next(t for t in p.turn_scores if t.turn_id == "d2-book")
    assert d2_book.dims.get("improvement") is False
    assert p.dimension_scores["improvement"] < 1.0


def test_modeled_latency_penalizes_wrong_routing():
    sc = resolve_personal_scenario("day-in-the-life")
    heavy = next(t for _, t in sc.all_turns() if t.kind == "heavy")
    on_laptop = modeled_latency(sc, heavy, "laptop")
    on_phone = modeled_latency(sc, heavy, "phone")
    # a heavy task is far slower stuck on the phone than handed to the laptop
    assert on_phone > on_laptop
