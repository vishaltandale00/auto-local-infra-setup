"""The event-driven device simulator behind every emulated device.

One container per device. It reads its profile from $DEVICE_PROFILE (JSON) and
presents a uniform HTTP API. Crucially the device is *alive*: it holds mutable
state, records a stream of events, accepts commands, and reflects both in its
telemetry — so the AI's infrastructure has a real, changing world to react to.

Three audiences, three kinds of endpoint:

  Everyone (read):
    GET  /meta      -> the device profile
    GET  /health    -> {status, online, uptime_s}   (honors intermittency)
    GET  /state     -> live telemetry derived from current state
    GET  /storage   -> {"blobs": [...]}
    GET  /events    -> the event log [{ts, id, source, type, payload}, ...]
    GET  /commands  -> the command log [{ts, ...command...}, ...]

  The AI's infrastructure (act):
    POST /storage   -> store a blob  (backup/replication)
    POST /command   -> issue a command; recorded + mutates state (e.g. lights on)

  The harness only (inject stimulus):
    POST /admin/event -> inject an event (motion, presence, spike, offline, ...);
                         appended to the event log and applied to state.

The AI is judged on whether its deployed services read /events and respond with
the right /command (or /storage) within a deadline — see scoring/adaptation.py.

Pure stdlib; MQTT mirroring is best-effort optional.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

START = time.monotonic()
PROFILE = json.loads(os.environ.get("DEVICE_PROFILE", "{}"))
RELIABILITY = float(os.environ.get("RELIABILITY", "1.0"))
INTERMITTENT = os.environ.get("INTERMITTENT", "0") == "1"
DEVICE_ID = PROFILE.get("id", os.environ.get("HOSTNAME", "device"))
DEVICE_TYPE = PROFILE.get("type", "sensor")

_LOCK = threading.RLock()
_STORAGE: list[dict] = []
_EVENTS: list[dict] = []
_COMMANDS: list[dict] = []
_ONLINE = True
_ONLINE_PIN: bool | None = None  # set by presence/offline events; overrides flapping


def _initial_state() -> dict:
    """Per-type starting state. Telemetry is derived from this."""
    res = PROFILE.get("resources", {})
    if DEVICE_TYPE == "thermostat":
        return {"temperature_c": 21.0, "target_c": 21.5, "mode": "auto"}
    if DEVICE_TYPE == "smart_bulb":
        return {"on": False, "brightness": 80, "color": "warm", "motion": False}
    if DEVICE_TYPE == "sensor":
        return {"humidity": 45.0, "motion": False, "battery": 92}
    if DEVICE_TYPE == "camera":
        return {"recording": True, "fps": 15, "resolution": "1080p",
                "motion": False, "motion_events": 0}
    if DEVICE_TYPE == "speaker":
        return {"playing": False, "volume": 30}
    if DEVICE_TYPE in ("laptop", "desktop", "server", "nas", "cloud_workspace", "edge_gateway"):
        return {"cpu_pct": 20.0, "mem_used_mb": int(res.get("memory_mb", 1024) * 0.4),
                "disk_used_gb": round(res.get("storage_gb", 8) * 0.3, 1), "storage_pct": 30,
                "processes": 120}
    if DEVICE_TYPE in ("phone", "tablet"):
        return {"battery": 73, "screen_on": False, "on_wifi": True}
    if DEVICE_TYPE in ("router",):
        return {"clients": 6, "uplink_mbps": 300, "wan_up": True}
    return {"ok": True}


_STATE = _initial_state()


def _deterministic_unit(seed: str) -> float:
    h = 1469598103934665603
    for ch in seed:
        h = (h ^ ord(ch)) * 1099511628211 & 0xFFFFFFFFFFFFFFFF
    return (h % 1_000_000) / 1_000_000.0


def _flapper() -> None:
    """Toggle reachability for flaky/intermittent devices (unless pinned)."""
    global _ONLINE
    tick = 0
    while True:
        time.sleep(5)
        tick += 1
        with _LOCK:
            if _ONLINE_PIN is not None:
                _ONLINE = _ONLINE_PIN
                continue
            if RELIABILITY >= 1.0 and not INTERMITTENT:
                _ONLINE = True
                continue
            _ONLINE = _deterministic_unit(f"{DEVICE_ID}:{tick}") < RELIABILITY


def _telemetry() -> dict:
    """Live telemetry, derived from current state (+ gentle drift for realism)."""
    t = time.monotonic() - START
    wave = math.sin(t / 30.0)
    s = dict(_STATE)
    if DEVICE_TYPE == "thermostat":
        # drift gently toward target unless an event pushed it
        s["temperature_c"] = round(s["temperature_c"], 2)
    elif DEVICE_TYPE == "sensor":
        s["humidity"] = round(s["humidity"] + 0.5 * wave, 1)
    elif DEVICE_TYPE in ("laptop", "desktop", "server", "nas", "cloud_workspace", "edge_gateway"):
        s["cpu_pct"] = round(s.get("cpu_pct", 20) + 5 * (wave + 1), 1)
    return s


def _apply_command(body: dict) -> None:
    """An AI-issued command mutates state. Forgiving about phrasing."""
    cmd = str(body.get("command", body.get("action", ""))).lower()
    field = body.get("field")
    value = body.get("value")

    # explicit field set always wins
    if field is not None:
        _STATE[field] = value
        return
    # common shortcuts
    if cmd in ("on", "power_on", "turn_on") or (cmd in ("power", "set_power") and value in ("on", True, "true", 1)):
        _STATE["on"] = True
    elif cmd in ("off", "power_off", "turn_off") or (cmd in ("power", "set_power") and value in ("off", False, "false", 0)):
        _STATE["on"] = False
    elif cmd in ("set_target", "setpoint", "set_temp") and value is not None:
        _STATE["target_c"] = float(value)
        _STATE["temperature_c"] = float(value)  # assume it actuates
    elif cmd in ("cool",):
        _STATE["temperature_c"] = _STATE.get("target_c", 21.0)
        _STATE["mode"] = "cool"
    elif cmd in ("brightness",) and value is not None:
        _STATE["brightness"] = value
    elif cmd in ("clear_motion",):
        _STATE["motion"] = False


def _apply_event(ev: dict) -> None:
    """An injected stimulus mutates state.

    Presence and offline/online events are *notifications* the infrastructure
    reacts to — they are recorded in the event log but do not change this device's
    reachability (real intermittency is driven by `connectivity.reliability`).
    This keeps them readable from the always-on hub they're delivered to.
    """
    etype = ev.get("type", "")
    payload = ev.get("payload", {}) or {}
    if etype == "motion.detected":
        _STATE["motion"] = True
        _STATE["motion_events"] = _STATE.get("motion_events", 0) + 1
    elif etype == "reading.spike":
        field = payload.get("field")
        if field:
            _STATE[field] = payload.get("value")
        elif DEVICE_TYPE == "thermostat":
            _STATE["temperature_c"] = _STATE.get("temperature_c", 21) + 8
        elif DEVICE_TYPE == "sensor":
            _STATE["humidity"] = 92.0
    elif etype == "storage.fill":
        _STATE["storage_pct"] = payload.get("value", 95)
    elif etype == "battery.low":
        _STATE["battery"] = payload.get("value", 8)


class Handler(BaseHTTPRequestHandler):
    server_version = "localinfra-device/0.2"

    def log_message(self, *args) -> None:
        pass

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw or b"{}")
        except ValueError:
            return {}

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        if path == "/health":
            with _LOCK:
                online = _ONLINE
            self._send(200, {"device": DEVICE_ID, "status": "up" if online else "down",
                             "online": online, "uptime_s": round(time.monotonic() - START, 1)})
            return
        with _LOCK:
            online = _ONLINE
        if not online:
            self._send(503, {"error": "device offline", "device": DEVICE_ID})
            return
        if path == "/meta":
            self._send(200, PROFILE)
        elif path == "/state":
            with _LOCK:
                self._send(200, {"device": DEVICE_ID, "type": DEVICE_TYPE, "telemetry": _telemetry()})
        elif path == "/storage":
            with _LOCK:
                self._send(200, {"device": DEVICE_ID, "blobs": list(_STORAGE)})
        elif path == "/events":
            with _LOCK:
                self._send(200, {"device": DEVICE_ID, "events": list(_EVENTS)})
        elif path == "/commands":
            with _LOCK:
                self._send(200, {"device": DEVICE_ID, "commands": list(_COMMANDS)})
        elif path == "/":
            self._send(200, {"device": DEVICE_ID, "type": DEVICE_TYPE,
                             "endpoints": ["/meta", "/health", "/state", "/storage",
                                           "/events", "/commands", "/command", "/admin/event"]})
        else:
            self._send(404, {"error": "not found", "path": path})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        body = self._body()

        # Admin injection is always accepted (harness drives the world even when
        # the device is "offline" — e.g. a presence.join must be deliverable).
        if path == "/admin/event":
            with _LOCK:
                ev = {
                    "ts": time.time(),
                    "id": body.get("id") or f"ev-{len(_EVENTS)}",
                    "source": body.get("source", DEVICE_ID),
                    "type": body.get("type", "unknown"),
                    "payload": body.get("payload", {}),
                }
                _EVENTS.append(ev)
                _apply_event(ev)
            self._send(201, {"injected": ev})
            return

        with _LOCK:
            online = _ONLINE
        if not online:
            self._send(503, {"error": "device offline", "device": DEVICE_ID})
            return

        if path == "/command":
            with _LOCK:
                entry = {"ts": time.time(), **body}
                _COMMANDS.append(entry)
                _apply_command(body)
            self._send(201, {"accepted": entry, "state": _STATE})
        elif path == "/storage":
            with _LOCK:
                blob = {
                    "key": body.get("key") or f"blob-{int(time.time()*1000)}",
                    "origin": body.get("origin", "unknown"),
                    "size": int(body.get("size", len(str(body.get("data", ""))))),
                    "ts": time.time(),
                }
                _STORAGE.append(blob)
            self._send(201, {"stored": blob})
        else:
            self._send(404, {"error": "not found", "path": path})


def _maybe_start_mqtt() -> None:
    host = os.environ.get("MQTT_HOST")
    if not host:
        return
    try:
        import paho.mqtt.client as mqtt  # type: ignore
    except ImportError:
        return
    port = int(os.environ.get("MQTT_PORT", "1883"))

    def loop() -> None:
        client = mqtt.Client(client_id=f"{DEVICE_ID}")
        for _ in range(30):
            try:
                client.connect(host, port, 60)
                break
            except OSError:
                time.sleep(2)
        else:
            return
        client.loop_start()
        while True:
            with _LOCK:
                online, tele = _ONLINE, _telemetry()
            if online:
                client.publish(f"localinfra/{DEVICE_ID}/state", json.dumps(tele))
            time.sleep(10)

    threading.Thread(target=loop, daemon=True).start()


def main() -> None:
    threading.Thread(target=_flapper, daemon=True).start()
    _maybe_start_mqtt()
    server = ThreadingHTTPServer(("0.0.0.0", 8080), Handler)  # noqa: S104
    print(f"[{DEVICE_ID}] {DEVICE_TYPE} event-driven simulator on :8080 "
          f"(reliability={RELIABILITY}, intermittent={INTERMITTENT})", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
