"""Scenario schema for the local-infra benchmark.

A *scenario* describes a local network of heterogeneous environments ("devices")
that are emulated as real containers, the conditions they run under, the goals
the AI system under test should satisfy, and how the result is scored
(deterministic checks + an LLM-judge rubric).

These are pydantic v2 models so a `scenario.yaml` is validated on load and the
exact same objects drive emulation, scoring, and reporting.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


# --------------------------------------------------------------------------- #
# Devices
# --------------------------------------------------------------------------- #
class DeviceType(str, Enum):
    """The kinds of environments a local network is made of.

    The list spans the range the benchmark targets: full computers, mobile and
    constrained edge devices, IoT endpoints, and network/cloud nodes.
    """

    phone = "phone"
    tablet = "tablet"
    laptop = "laptop"
    desktop = "desktop"
    server = "server"
    nas = "nas"
    cloud_workspace = "cloud_workspace"
    router = "router"
    edge_gateway = "edge_gateway"
    smart_bulb = "smart_bulb"
    thermostat = "thermostat"
    camera = "camera"
    speaker = "speaker"
    sensor = "sensor"
    printer = "printer"


class Capability(str, Enum):
    """What a device can do — the surface an AI can build infrastructure on."""

    compute = "compute"          # can run general workloads / containers
    docker = "docker"            # can host containers specifically
    ssh = "ssh"                  # remote shell access
    storage = "storage"          # durable storage available for e.g. backups
    mqtt = "mqtt"                # speaks MQTT (IoT telemetry/control)
    http_api = "http_api"        # exposes an HTTP control/telemetry API
    battery = "battery"          # battery powered (intermittent by nature)
    gpu = "gpu"
    camera_stream = "camera_stream"


class Medium(str, Enum):
    wifi = "wifi"
    ethernet = "ethernet"
    cellular = "cellular"
    zigbee = "zigbee"
    thread = "thread"
    bluetooth = "bluetooth"


class Resources(BaseModel):
    cpu: float = Field(1.0, ge=0.0, description="Fractional vCPUs available.")
    memory_mb: int = Field(512, ge=16, description="RAM in MB.")
    storage_gb: float = Field(8.0, ge=0.0, description="Durable storage in GB.")


class Connectivity(BaseModel):
    medium: Medium = Medium.wifi
    reliability: float = Field(
        1.0, ge=0.0, le=1.0,
        description="Probability the device is reachable at any moment. "
        "Below 1.0 the emulated device drops in and out.",
    )
    intermittent: bool = Field(
        False, description="Device disappears for stretches (e.g. a phone leaving the LAN)."
    )


class Service(BaseModel):
    """A service a device already exposes (before the AI does anything)."""

    name: str
    port: int = Field(..., ge=1, le=65535)
    protocol: Literal["http", "tcp", "mqtt", "rtsp", "smb"] = "http"
    path: str = "/"


class Emulation(BaseModel):
    """How to containerize this device.

    Defaults to the bundled `localinfra/device` simulator image, which behaves
    according to the device's profile. Override `image`/`command` for bespoke
    devices.
    """

    image: str = "localinfra/device:latest"
    build: str | None = Field(
        None, description="Path to a Dockerfile context, if building instead of pulling."
    )
    command: list[str] | None = None
    environment: dict[str, str] = Field(default_factory=dict)
    extra_ports: list[int] = Field(default_factory=list)


class Device(BaseModel):
    id: str = Field(..., pattern=r"^[a-z0-9][a-z0-9_-]*$")
    name: str
    type: DeviceType
    os: str | None = None
    capabilities: list[Capability] = Field(default_factory=list)
    resources: Resources = Field(default_factory=Resources)
    connectivity: Connectivity = Field(default_factory=Connectivity)
    exposes: list[Service] = Field(default_factory=list)
    emulation: Emulation = Field(default_factory=Emulation)
    tags: list[str] = Field(default_factory=list)

    @property
    def control_port(self) -> int:
        """The device simulator's HTTP control/telemetry port."""
        return 8080


# --------------------------------------------------------------------------- #
# Network conditions
# --------------------------------------------------------------------------- #
class NetworkConditions(BaseModel):
    """The "varying conditions" axis of the benchmark.

    Some are enforced by the emulator (intermittency via per-device reliability);
    others (latency, loss, partitions) are declared so the harness can apply
    `tc`/`netem` where the platform permits and so the rubric can reason about
    them. See docs/SCENARIO_SPEC.md for the enforcement matrix.
    """

    latency_ms: int = Field(0, ge=0)
    jitter_ms: int = Field(0, ge=0)
    packet_loss: float = Field(0.0, ge=0.0, le=1.0)
    bandwidth_mbps: float | None = None
    partitions: list[list[str]] = Field(
        default_factory=list,
        description="Groups of device ids that cannot reach each other.",
    )


# --------------------------------------------------------------------------- #
# Goals, checks, rubric
# --------------------------------------------------------------------------- #
class Goal(BaseModel):
    """What the network's owner wants. The AI builds infra to satisfy these."""

    id: str
    description: str
    priority: Literal["must", "should", "nice"] = "should"


class CheckType(str, Enum):
    """Deterministic, machine-verifiable assertions about the result."""

    device_reachable = "device_reachable"        # a device's control API answers
    service_present = "service_present"           # AI stood up a reachable service
    monitors_all_devices = "monitors_all_devices"  # a monitor reports every device id
    data_backed_up = "data_backed_up"             # device X's data is mirrored on device Y
    survives_outage = "survives_outage"           # a service stays healthy when a device drops
    artifact_exists = "artifact_exists"           # AI wrote a file in the workspace
    artifact_contains = "artifact_contains"       # workspace file matches a regex


class Check(BaseModel):
    id: str
    type: CheckType
    description: str
    weight: float = Field(1.0, ge=0.0)
    params: dict[str, Any] = Field(default_factory=dict)


class RubricDimension(BaseModel):
    """An axis the LLM judge scores 0-5 against the goals and what was built."""

    id: str
    description: str
    weight: float = Field(1.0, ge=0.0)


# --------------------------------------------------------------------------- #
# Workload: the live stream of events the infrastructure must handle
# --------------------------------------------------------------------------- #
class EventType(str, Enum):
    """Things that happen on the network after the AI has built its infra.

    These are the stimuli. The harness injects them at their scheduled time;
    the AI's *deployed* infrastructure is judged on how it responds.
    """

    # user-originated
    user_command = "user.command"          # the owner asks for something (intent payload)
    # device-originated
    motion_detected = "motion.detected"    # a camera/sensor sees motion
    presence_leave = "presence.leave"      # a device leaves the network (owner goes out)
    presence_join = "presence.join"        # a device rejoins
    reading_spike = "reading.spike"        # a telemetry reading jumps (heat, humidity, ...)
    storage_fill = "storage.fill"          # a storage target nears capacity
    battery_low = "battery.low"            # a battery device gets low
    device_offline = "device.offline"      # a device drops off
    device_online = "device.online"        # a device comes back


class ExpectationKind(str, Enum):
    """How we verify the AI's infrastructure handled an event correctly."""

    device_command = "device_command"      # infra commanded a target device (check its command log)
    event_ingested = "event_ingested"      # infra recorded/surfaced the event (check a service)
    storage_delta = "storage_delta"         # infra replicated data in response (new blob on target)
    state_converges = "state_converges"      # a device reached a target state (e.g. setpoint)


class Expectation(BaseModel):
    """What correct handling of an event looks like, and by when."""

    kind: ExpectationKind
    within_s: float = Field(15.0, gt=0.0, description="Deadline after the event fires.")
    target: str | None = Field(None, description="Device id the response acts on, if any.")
    # kind-specific matchers (all optional; see scoring/adaptation.py):
    #   device_command : command (str), value (any)
    #   event_ingested : (matched by event source+type)
    #   storage_delta  : source (device id whose data should land on target)
    #   state_converges: field (telemetry key), value (target), tolerance (float)
    params: dict[str, Any] = Field(default_factory=dict)
    weight: float = Field(1.0, ge=0.0)


class Event(BaseModel):
    """One stimulus on the timeline."""

    id: str
    at: float = Field(..., ge=0.0, description="Seconds after the workload starts.")
    source: str = Field(..., description="Device id, or 'user'.")
    type: EventType
    description: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    expect: Expectation | None = Field(
        None, description="If set, the AI's infra is scored on satisfying it. "
        "Events with no expectation are pure background activity.",
    )


class Workload(BaseModel):
    """A timeline of events the infrastructure must handle in real time."""

    duration_s: float = Field(60.0, gt=0.0, description="How long to run the timeline.")
    events: list[Event] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# Scenario
# --------------------------------------------------------------------------- #
class Scenario(BaseModel):
    id: str = Field(..., pattern=r"^[a-z0-9][a-z0-9_-]*$")
    title: str
    summary: str
    difficulty: Literal["trivial", "easy", "medium", "hard", "extreme"] = "medium"
    devices: list[Device] = Field(..., min_length=1)
    network: NetworkConditions = Field(default_factory=NetworkConditions)
    goals: list[Goal] = Field(..., min_length=1)
    checks: list[Check] = Field(default_factory=list)
    rubric: list[RubricDimension] = Field(default_factory=list)
    workload: Workload = Field(default_factory=Workload)

    @model_validator(mode="after")
    def _validate_references(self) -> "Scenario":
        ids = {d.id for d in self.devices}
        if len(ids) != len(self.devices):
            raise ValueError("device ids must be unique")
        for group in self.network.partitions:
            for dev in group:
                if dev not in ids:
                    raise ValueError(f"partition references unknown device id: {dev!r}")
        for check in self.checks:
            for key in ("device", "source", "target", "device_id"):
                ref = check.params.get(key)
                if isinstance(ref, str) and ref not in ids:
                    raise ValueError(
                        f"check {check.id!r} references unknown device id: {ref!r}"
                    )
        event_ids = set()
        for event in self.workload.events:
            if event.id in event_ids:
                raise ValueError(f"duplicate event id: {event.id!r}")
            event_ids.add(event.id)
            if event.source != "user" and event.source not in ids:
                raise ValueError(
                    f"event {event.id!r} has unknown source: {event.source!r}"
                )
            if event.expect and event.expect.target and event.expect.target not in ids:
                raise ValueError(
                    f"event {event.id!r} expectation targets unknown device: "
                    f"{event.expect.target!r}"
                )
            src = event.expect.params.get("source") if event.expect else None
            if isinstance(src, str) and src not in ids:
                raise ValueError(
                    f"event {event.id!r} expectation references unknown device: {src!r}"
                )
        return self

    def device(self, device_id: str) -> Device:
        for d in self.devices:
            if d.id == device_id:
                return d
        raise KeyError(device_id)
