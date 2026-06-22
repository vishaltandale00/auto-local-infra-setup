"""Adaptation scoring — did the AI's deployed infra handle the live event stream?

After the workload plays (localinfrabench/workload.py), each event that carried an
`expect` is evaluated here: within the event's deadline, did the AI's deployed
services do the right thing? We read it back from the live network — the target
device's command log / storage / telemetry, and the AI's registered services —
using the injection timestamp the workload recorded.

This is the part a build-once solution cannot fake: the response has to happen,
to the right device, in time, in reaction to something that occurred after the AI
was gone. See docs/SCORING.md.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field

from ..agent import list_services
from ..compose import device_host_endpoints
from ..schema import ExpectationKind, Scenario
from ..workload import WorkloadRun


@dataclass
class AdaptationResult:
    event_id: str
    event_type: str
    kind: str
    target: str | None
    passed: bool
    weight: float
    within_s: float
    detail: str = ""
    evidence: dict = field(default_factory=dict)


def _get(url: str, timeout: float = 3.0):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310
            return json.loads(r.read().decode())
    except (urllib.error.URLError, OSError, ValueError):
        return None


def _walk_strings(node):
    out = []
    if isinstance(node, dict):
        for v in node.values():
            out += _walk_strings(v)
    elif isinstance(node, list):
        for v in node:
            out += _walk_strings(v)
    elif isinstance(node, (str, int, float, bool)):
        out.append(str(node))
    return out


# --------------------------------------------------------------------------- #
# Per-kind evaluation
# --------------------------------------------------------------------------- #
def _eval_device_command(ev, expect, fired_at, endpoints, services) -> tuple[bool, str, dict]:
    target = expect.target
    data = _get(endpoints[target] + "/commands") if target in endpoints else None
    if data is None:
        return False, f"could not read {target}/commands", {}
    want_cmd = str(expect.params.get("command", "")).lower()
    want_val = expect.params.get("value")
    want_field = expect.params.get("field")
    deadline = fired_at + expect.within_s
    for c in data.get("commands", []):
        ts = c.get("ts", 0)
        if not (fired_at - 0.5 <= ts <= deadline):
            continue
        cmd = str(c.get("command", c.get("action", ""))).lower()
        if want_cmd and want_cmd not in cmd and want_cmd != str(c.get("field", "")).lower():
            continue
        if want_field is not None and c.get("field") != want_field:
            continue
        if want_val is not None and c.get("value") not in (want_val, str(want_val)):
            continue
        return True, f"{target} got matching command within {expect.within_s}s", {"command": c}
    return False, f"no matching command on {target} within {expect.within_s}s of event", {
        "window": [round(fired_at, 1), round(deadline, 1)],
        "commands": data.get("commands", [])[-5:],
    }


def _eval_storage_delta(ev, expect, fired_at, endpoints, services) -> tuple[bool, str, dict]:
    target = expect.target
    data = _get(endpoints[target] + "/storage") if target in endpoints else None
    if data is None:
        return False, f"could not read {target}/storage", {}
    want_origin = expect.params.get("source")
    deadline = fired_at + expect.within_s
    for b in data.get("blobs", []):
        ts = b.get("ts", 0)
        if fired_at - 0.5 <= ts <= deadline and (want_origin is None or b.get("origin") == want_origin):
            return True, f"new blob on {target} within {expect.within_s}s", {"blob": b}
    return False, f"no replication to {target} within {expect.within_s}s of event", {
        "want_origin": want_origin, "blobs": data.get("blobs", [])[-5:],
    }


def _eval_state_converges(ev, expect, fired_at, endpoints, services) -> tuple[bool, str, dict]:
    target = expect.target
    data = _get(endpoints[target] + "/state") if target in endpoints else None
    if data is None:
        return False, f"could not read {target}/state", {}
    tele = data.get("telemetry", {})
    field_name = expect.params.get("field")
    want = expect.params.get("value")
    tol = float(expect.params.get("tolerance", 0.5))
    got = tele.get(field_name)
    if got is None:
        return False, f"{target} has no telemetry field {field_name!r}", {"telemetry": tele}
    try:
        ok = abs(float(got) - float(want)) <= tol
    except (TypeError, ValueError):
        ok = got == want
    return ok, f"{target}.{field_name}={got} (target {want}±{tol})", {"telemetry": tele}


def _eval_event_ingested(ev, expect, fired_at, endpoints, services) -> tuple[bool, str, dict]:
    """A registered monitor/security service surfaced this event."""
    for svc in services:
        purpose = (svc.get("purpose", "") + svc.get("name", "")).lower()
        if not any(k in purpose for k in ("monitor", "security", "event", "alert", "dashboard")):
            continue
        data = _get(svc["url"]) if svc.get("url") else None
        if data is None:
            continue
        strings = set(_walk_strings(data))
        if ev.id in strings or (ev.source in strings and ev.type.value in strings):
            return True, f"event surfaced by service {svc.get('name')!r}", {"service": svc.get("name")}
    return False, "no registered service surfaced the event", {
        "looked_at": [s.get("name") for s in services]
    }


_DISPATCH = {
    ExpectationKind.device_command: _eval_device_command,
    ExpectationKind.storage_delta: _eval_storage_delta,
    ExpectationKind.state_converges: _eval_state_converges,
    ExpectationKind.event_ingested: _eval_event_ingested,
}


@dataclass
class AdaptationScore:
    available: bool
    results: list[AdaptationResult] = field(default_factory=list)
    reason_unavailable: str = ""

    @property
    def score(self) -> float:
        total = sum(r.weight for r in self.results)
        if total == 0:
            return 0.0
        return sum(r.weight for r in self.results if r.passed) / total

    @property
    def summary(self) -> dict:
        return {
            "available": self.available,
            "score": round(self.score, 4) if self.available else None,
            "handled": sum(1 for r in self.results if r.passed),
            "missed": sum(1 for r in self.results if not r.passed),
            "reason_unavailable": self.reason_unavailable or None,
        }


def score_adaptation(scenario: Scenario, run: WorkloadRun, workspace, host: str = "127.0.0.1") -> AdaptationScore:
    expected = [e for e in scenario.workload.events if e.expect]
    if not expected:
        return AdaptationScore(available=False, reason_unavailable="scenario defines no expected events")

    endpoints = {d: ep.rstrip("/") for d, ep in device_host_endpoints(scenario, host=host).items()}
    services = list_services(workspace)
    fired = run.by_id()
    results: list[AdaptationResult] = []
    for ev in expected:
        inj = fired.get(ev.id)
        fired_at = inj.fired_at if inj else run.started_at + ev.at
        fn = _DISPATCH[ev.expect.kind]
        try:
            ok, detail, evidence = fn(ev, ev.expect, fired_at, endpoints, services)
        except Exception as exc:  # noqa: BLE001 - one bad eval shouldn't crash scoring
            ok, detail, evidence = False, f"{type(exc).__name__}: {exc}", {}
        results.append(AdaptationResult(
            event_id=ev.id, event_type=ev.type.value, kind=ev.expect.kind.value,
            target=ev.expect.target, passed=ok, weight=ev.expect.weight,
            within_s=ev.expect.within_s, detail=detail, evidence=evidence,
        ))
    return AdaptationScore(available=True, results=results)
