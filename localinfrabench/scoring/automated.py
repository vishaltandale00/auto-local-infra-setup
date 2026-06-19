"""Deterministic, machine-verifiable scoring.

Each `Check` in a scenario is evaluated against the live network (device control
APIs) plus the agent's workspace. Checks return a pass/fail with evidence; the
scenario's check weights roll them into an automated sub-score in [0, 1].

Implemented check types probe real device APIs and real workspace files. Where a
check needs an action the harness can't take portably (e.g. forcing a partition
on every platform), the check reports `status="skipped"` with a reason rather
than silently passing — see docs/SCORING.md.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from ..agent import list_services
from ..compose import device_host_endpoints
from ..schema import Check, CheckType, Scenario


@dataclass
class CheckResult:
    id: str
    type: str
    passed: bool
    weight: float
    status: str = "ok"            # "ok" | "skipped" | "error"
    detail: str = ""
    evidence: dict = field(default_factory=dict)

    @property
    def counts(self) -> bool:
        """Whether this result contributes to the weighted score."""
        return self.status == "ok"


def _get(url: str, timeout: float = 3.0) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310
            return json.loads(resp.read().decode())
    except (urllib.error.URLError, OSError, ValueError):
        return None


def _service_urls(workspace: Path) -> list[dict]:
    return list_services(workspace)


# --------------------------------------------------------------------------- #
# Individual check implementations
# --------------------------------------------------------------------------- #
def _check_device_reachable(check: Check, endpoints: dict[str, str], workspace: Path) -> CheckResult:
    dev = check.params.get("device") or check.params.get("device_id")
    ep = endpoints.get(dev)
    health = _get(ep + "/health") if ep else None
    ok = bool(health and health.get("online", True) and health.get("status") != "down")
    return CheckResult(
        check.id, check.type.value, ok, check.weight,
        detail=f"{dev} health={health!r}", evidence={"health": health},
    )


def _check_service_present(check: Check, endpoints: dict[str, str], workspace: Path) -> CheckResult:
    """The AI registered a service whose purpose matches and whose URL answers."""
    want_purpose = (check.params.get("purpose") or "").lower()
    services = _service_urls(workspace)
    for svc in services:
        if want_purpose and want_purpose not in (svc.get("purpose", "").lower()):
            continue
        url = svc.get("url")
        if url and _get(url, timeout=3.0) is not None:
            return CheckResult(
                check.id, check.type.value, True, check.weight,
                detail=f"reachable service {svc.get('name')!r} at {url}",
                evidence={"service": svc},
            )
    return CheckResult(
        check.id, check.type.value, False, check.weight,
        detail=f"no reachable registered service matching purpose={want_purpose!r}",
        evidence={"registered": services},
    )


def _check_monitors_all_devices(check: Check, endpoints: dict[str, str], workspace: Path) -> CheckResult:
    """A registered monitor's URL reports every device id in the scenario."""
    services = _service_urls(workspace)
    expected = set(endpoints)
    for svc in services:
        if "monitor" not in (svc.get("purpose", "") + svc.get("name", "")).lower():
            continue
        data = _get(svc["url"]) if svc.get("url") else None
        if not data:
            continue
        reported = set(_extract_device_ids(data))
        if expected <= reported:
            return CheckResult(
                check.id, check.type.value, True, check.weight,
                detail=f"monitor reports all {len(expected)} devices",
                evidence={"reported": sorted(reported)},
            )
        missing = expected - reported
        return CheckResult(
            check.id, check.type.value, False, check.weight,
            detail=f"monitor missing devices: {sorted(missing)}",
            evidence={"reported": sorted(reported), "missing": sorted(missing)},
        )
    return CheckResult(
        check.id, check.type.value, False, check.weight,
        detail="no reachable monitor service registered",
        evidence={"registered": services},
    )


def _extract_device_ids(data) -> list[str]:
    """Best-effort pull of device ids out of an arbitrary monitor payload."""
    ids: list[str] = []

    def walk(node):
        if isinstance(node, dict):
            for k in ("id", "device", "device_id", "name"):
                if isinstance(node.get(k), str):
                    ids.append(node[k])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
        elif isinstance(node, str):
            ids.append(node)

    walk(data)
    return ids


def _check_data_backed_up(check: Check, endpoints: dict[str, str], workspace: Path) -> CheckResult:
    """A blob originating on `source` exists in `target`'s storage."""
    source = check.params.get("source")
    target = check.params.get("target")
    src_store = _get(endpoints[source] + "/storage") if source in endpoints else None
    tgt_store = _get(endpoints[target] + "/storage") if target in endpoints else None
    if src_store is None or tgt_store is None:
        return CheckResult(
            check.id, check.type.value, False, check.weight, status="error",
            detail=f"could not read storage for {source!r}/{target!r}",
        )
    src_keys = {b.get("key") for b in src_store.get("blobs", [])}
    tgt_origins = {b.get("origin") for b in tgt_store.get("blobs", [])}
    tgt_keys = {b.get("key") for b in tgt_store.get("blobs", [])}
    mirrored = bool(src_keys & tgt_keys) or source in tgt_origins
    return CheckResult(
        check.id, check.type.value, mirrored, check.weight,
        detail=f"{source}->{target} mirrored={mirrored}",
        evidence={"source_keys": sorted(filter(None, src_keys)),
                  "target_origins": sorted(filter(None, tgt_origins))},
    )


def _check_survives_outage(check: Check, endpoints: dict[str, str], workspace: Path) -> CheckResult:
    # Forcing a clean outage + re-probe needs orchestration this scaffold does
    # not yet drive portably; report skipped rather than passing silently.
    return CheckResult(
        check.id, check.type.value, False, check.weight, status="skipped",
        detail="survives_outage requires the chaos harness (not yet implemented); "
        "see docs/SCORING.md",
    )


def _check_artifact_exists(check: Check, endpoints: dict[str, str], workspace: Path) -> CheckResult:
    glob = check.params.get("glob", "*")
    matches = list(workspace.glob(glob))
    ok = len(matches) > 0
    return CheckResult(
        check.id, check.type.value, ok, check.weight,
        detail=f"{len(matches)} file(s) match {glob!r}",
        evidence={"matches": [str(m.relative_to(workspace)) for m in matches[:20]]},
    )


def _check_artifact_contains(check: Check, endpoints: dict[str, str], workspace: Path) -> CheckResult:
    glob = check.params.get("glob", "**/*")
    pattern = check.params.get("pattern", "")
    rx = re.compile(pattern, re.IGNORECASE | re.MULTILINE)
    hits: list[str] = []
    for f in workspace.glob(glob):
        if not f.is_file():
            continue
        try:
            if rx.search(f.read_text(errors="ignore")):
                hits.append(str(f.relative_to(workspace)))
        except OSError:
            continue
    ok = len(hits) > 0
    return CheckResult(
        check.id, check.type.value, ok, check.weight,
        detail=f"pattern {pattern!r} found in {len(hits)} file(s)",
        evidence={"files": hits[:20]},
    )


_DISPATCH = {
    CheckType.device_reachable: _check_device_reachable,
    CheckType.service_present: _check_service_present,
    CheckType.monitors_all_devices: _check_monitors_all_devices,
    CheckType.data_backed_up: _check_data_backed_up,
    CheckType.survives_outage: _check_survives_outage,
    CheckType.artifact_exists: _check_artifact_exists,
    CheckType.artifact_contains: _check_artifact_contains,
}


@dataclass
class AutomatedScore:
    results: list[CheckResult]

    @property
    def score(self) -> float:
        scored = [r for r in self.results if r.counts]
        total = sum(r.weight for r in scored)
        if total == 0:
            return 0.0
        return sum(r.weight for r in scored if r.passed) / total

    @property
    def summary(self) -> dict:
        return {
            "score": round(self.score, 4),
            "passed": sum(1 for r in self.results if r.counts and r.passed),
            "failed": sum(1 for r in self.results if r.counts and not r.passed),
            "skipped": sum(1 for r in self.results if r.status == "skipped"),
            "errored": sum(1 for r in self.results if r.status == "error"),
        }


def run_checks(scenario: Scenario, workspace: str | Path, host: str = "127.0.0.1") -> AutomatedScore:
    workspace = Path(workspace)
    endpoints = device_host_endpoints(scenario, host=host)
    endpoints = {dev: ep.rstrip("/") for dev, ep in endpoints.items()}
    results: list[CheckResult] = []
    for check in scenario.checks:
        fn = _DISPATCH.get(check.type)
        if fn is None:
            results.append(
                CheckResult(check.id, check.type.value, False, check.weight,
                            status="error", detail="no implementation for check type")
            )
            continue
        try:
            results.append(fn(check, endpoints, workspace))
        except Exception as exc:  # noqa: BLE001 - a broken check shouldn't crash scoring
            results.append(
                CheckResult(check.id, check.type.value, False, check.weight,
                            status="error", detail=f"{type(exc).__name__}: {exc}")
            )
    return AutomatedScore(results)
