import pytest

from localinfrabench.report import _ADAPTATION_SHARE, ScenarioResult
from localinfrabench.loader import resolve_scenario
from localinfrabench.scoring.adaptation import AdaptationResult, AdaptationScore
from localinfrabench.scoring.automated import AutomatedScore
from localinfrabench.scoring.rubric import RubricScore
from localinfrabench.workload import _pick_hub, _resolve_delivery_device
from localinfrabench.schema import Scenario, Device, DeviceType, Goal, Event, EventType, Expectation, ExpectationKind, Workload


def test_all_scenarios_have_scored_workloads():
    for sid in ("solo-laptop", "personal-devices", "studio-smart-home",
                "family-home", "smart-home-pro"):
        sc = resolve_scenario(sid)
        scored = [e for e in sc.workload.events if e.expect]
        assert scored, f"{sid} has no scored events"


def test_presence_events_route_to_an_always_on_hub():
    sc = resolve_scenario("studio-smart-home")
    hub = _pick_hub(sc)
    # the hub must not be an intermittent device
    assert not sc.device(hub).connectivity.intermittent
    leave = next(e for e in sc.workload.events if e.type is EventType.presence_leave)
    # presence is observed centrally, never delivered to the (leaving) phone
    assert _resolve_delivery_device(sc, leave) == hub
    assert leave.source == "phone"


def test_motion_event_delivered_to_its_own_device():
    sc = resolve_scenario("family-home")
    motion = next(e for e in sc.workload.events
                  if e.type is EventType.motion_detected and e.source == "sensor-motion")
    assert _resolve_delivery_device(sc, motion) == "sensor-motion"


def test_unknown_event_source_rejected():
    with pytest.raises(ValueError):
        Scenario(
            id="t", title="t", summary="s",
            devices=[Device(id="a", name="A", type=DeviceType.laptop)],
            goals=[Goal(id="g", description="d")],
            workload=Workload(events=[
                Event(id="e", at=1, source="ghost", type=EventType.motion_detected)
            ]),
        )


def test_adaptation_dominates_score_on_hard_scenarios():
    # build-once perfect, adaptation zero: the harder the scenario, the lower the
    # operational score should fall (adaptation share rises with difficulty).
    def op(diff):
        return ScenarioResult(
            scenario_id="x", title="x", difficulty=diff, agent="a",
            automated=AutomatedScore(results=[]),  # score 0 by default; override below
            rubric=RubricScore(available=False),
            adaptation=AdaptationScore(available=True, results=[
                AdaptationResult("e", "motion.detected", "device_command", "b",
                                 passed=False, weight=1.0, within_s=10),
            ]),
        )
    # make build-once = 1.0 by using a passed check
    from localinfrabench.scoring.automated import CheckResult
    res = []
    for diff in ("easy", "extreme"):
        r = op(diff)
        r.automated = AutomatedScore(results=[
            CheckResult("c", "device_reachable", passed=True, weight=1.0)
        ])
        res.append(r.operational)
    easy_op, extreme_op = res
    # adaptation (0.0) drags operational down further at higher difficulty
    assert extreme_op < easy_op
    assert _ADAPTATION_SHARE["extreme"] > _ADAPTATION_SHARE["easy"]


def test_operational_falls_back_to_build_once_without_workload():
    from localinfrabench.scoring.automated import CheckResult
    r = ScenarioResult(
        scenario_id="x", title="x", difficulty="hard", agent="a",
        automated=AutomatedScore(results=[CheckResult("c", "x", passed=True, weight=1.0)]),
        rubric=RubricScore(available=False),
        adaptation=AdaptationScore(available=False),
    )
    assert r.operational == 1.0
