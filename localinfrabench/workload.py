"""Play a scenario's workload — the live stream of events — against the network.

After the AI's infrastructure is deployed, the harness plays the timeline in real
time: each event is injected onto its source device's ``/admin/event`` at its
scheduled offset. The AI's deployed services are expected to be polling device
``/events`` and to respond (via ``/command`` or ``/storage``) before the event's
deadline. We record the actual injection time of each event so the scorer can
evaluate "did the response happen within ``within_s``?".

This is what makes the benchmark measure adaptation rather than build-once setup:
a static monitor/backup cannot satisfy "motion fired at t → lights on by t+5s".
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from .compose import device_host_endpoints
from .schema import Scenario

# device types/tags treated as a "control surface" the owner acts through,
# used to deliver source="user" events.
_CONTROL_TYPES = ("tablet", "speaker", "phone", "router", "edge_gateway")

# Always-on observer types/tags. Presence and offline/online events are about a
# device's *network presence*, which the infrastructure observes centrally — they
# can't be read back off the device that just left, so we inject them onto a hub.
_HUB_TAGS = {"always-on", "gateway", "hub-candidate", "durable"}
_HUB_TYPES = ("router", "edge_gateway", "server", "nas", "cloud_workspace")
_PRESENCE_TYPES = {"presence.leave", "presence.join", "device.offline", "device.online"}


@dataclass
class InjectedEvent:
    event_id: str
    type: str
    source: str           # logical source ("user" or device id)
    delivered_to: str     # device id the event was physically injected onto
    fired_at: float       # wall-clock time of injection (time.time())
    ok: bool


@dataclass
class WorkloadRun:
    started_at: float
    injected: list[InjectedEvent] = field(default_factory=list)

    def by_id(self) -> dict[str, InjectedEvent]:
        return {e.event_id: e for e in self.injected}


def _post(url: str, payload: dict, timeout: float = 3.0) -> bool:
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout):  # noqa: S310
            return True
    except (urllib.error.URLError, OSError):
        return False


def _pick_hub(scenario: Scenario) -> str:
    """An always-on device that can always be polled for centrally-observed events."""
    for d in scenario.devices:
        if _HUB_TAGS & set(d.tags) and not d.connectivity.intermittent:
            return d.id
    for t in _HUB_TYPES:
        for d in scenario.devices:
            if d.type.value == t and not d.connectivity.intermittent:
                return d.id
    return scenario.devices[0].id


def _resolve_delivery_device(scenario: Scenario, event) -> str:
    """Which device an event is physically injected onto.

    - Presence / offline-online events are observed centrally → an always-on hub
      (the leaving device is, by definition, no longer readable).
    - User commands arrive through a control surface the owner uses.
    - Everything else (motion, readings, storage) is emitted by its own device.
    """
    # Presence/offline-online are centrally observed; a user command is received by
    # the always-on control plane — both must stay readable when the phone roams.
    if event.type.value in _PRESENCE_TYPES or event.type.value == "user.command":
        return _pick_hub(scenario)
    if event.source == "user":
        for d in scenario.devices:
            if "control-surface" in d.tags:
                return d.id
        for t in _CONTROL_TYPES:
            for d in scenario.devices:
                if d.type.value == t:
                    return d.id
        return scenario.devices[0].id
    return event.source


def play_workload(
    scenario: Scenario,
    *,
    host: str = "127.0.0.1",
    on_event=None,
) -> WorkloadRun:
    """Play the scenario's workload in real time. Blocks for workload.duration_s.

    `on_event(InjectedEvent)` is an optional callback fired as each event lands.
    """
    endpoints = {d: ep.rstrip("/") for d, ep in device_host_endpoints(scenario, host=host).items()}
    wl = scenario.workload
    events = sorted(wl.events, key=lambda e: e.at)

    start = time.monotonic()
    run = WorkloadRun(started_at=time.time())

    for ev in events:
        # wait until this event's scheduled offset
        wait = (start + ev.at) - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        target_dev = _resolve_delivery_device(scenario, ev)
        ok = _post(
            endpoints[target_dev] + "/admin/event",
            {"id": ev.id, "type": ev.type.value, "source": ev.source, "payload": ev.payload},
        )
        injected = InjectedEvent(
            event_id=ev.id, type=ev.type.value, source=ev.source,
            delivered_to=target_dev, fired_at=time.time(), ok=ok,
        )
        run.injected.append(injected)
        if on_event:
            on_event(injected)

    # let the timeline's tail play out so late deadlines can still be met
    remaining = (start + wl.duration_s) - time.monotonic()
    if remaining > 0:
        time.sleep(remaining)
    return run
