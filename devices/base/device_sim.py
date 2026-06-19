"""The device simulator that stands behind every emulated device.

One container per device. It reads its profile from $DEVICE_PROFILE (JSON) and
presents a uniform HTTP control API so an AI building infrastructure has a real
surface to discover, monitor, and act on:

    GET  /meta      -> the device profile (type, capabilities, resources, tags)
    GET  /health    -> {status, online, uptime_s}  (honors intermittency)
    GET  /state     -> device-type-specific live state + telemetry
    GET  /storage   -> {"blobs": [{key, origin, size, ts}]}  (for backup checks)
    POST /storage   -> store a blob: {key, origin?, size?, data?}

Behavior is shaped by the profile:
  * connectivity.reliability < 1.0 and intermittent make the device drop in and
    out — /health reports online=false and most endpoints return 503 while down.
  * IoT types (smart_bulb, thermostat, sensor, camera) emit telemetry on /state
    and, when MQTT_HOST is set and paho-mqtt is installed, publish to MQTT.

Pure stdlib (http.server) so the image stays tiny; MQTT is best-effort optional.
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

# In-memory "durable" storage for backup/sync checks.
_STORAGE_LOCK = threading.Lock()
_STORAGE: list[dict] = []

# Online/offline state, driven by a background flapper for intermittent devices.
_ONLINE = True


def _deterministic_unit(seed: str) -> float:
    """A stable pseudo-random float in [0,1) from a string seed (no global RNG)."""
    h = 1469598103934665603
    for ch in seed:
        h = (h ^ ord(ch)) * 1099511628211 & 0xFFFFFFFFFFFFFFFF
    return (h % 1_000_000) / 1_000_000.0


def _flapper() -> None:
    """Toggle online state for devices that are flaky or intermittent."""
    global _ONLINE
    tick = 0
    while True:
        time.sleep(5)
        tick += 1
        if RELIABILITY >= 1.0 and not INTERMITTENT:
            _ONLINE = True
            continue
        # Each 5s window, decide presence from reliability + a per-tick seed.
        roll = _deterministic_unit(f"{DEVICE_ID}:{tick}")
        _ONLINE = roll < RELIABILITY


def _telemetry() -> dict:
    """Device-type-specific live readings."""
    t = time.monotonic() - START
    wave = math.sin(t / 30.0)
    if DEVICE_TYPE == "thermostat":
        return {"temperature_c": round(21.0 + 2.0 * wave, 2), "target_c": 21.5, "mode": "auto"}
    if DEVICE_TYPE == "smart_bulb":
        return {"on": _deterministic_unit(f"{DEVICE_ID}:bulb") > 0.5, "brightness": 80, "color": "warm"}
    if DEVICE_TYPE == "sensor":
        return {"humidity": round(45 + 5 * wave, 1), "motion": False, "battery": 92}
    if DEVICE_TYPE == "camera":
        return {"recording": True, "fps": 15, "resolution": "1080p", "motion_events": 3}
    if DEVICE_TYPE == "speaker":
        return {"playing": False, "volume": 30}
    if DEVICE_TYPE in ("laptop", "desktop", "server", "nas", "cloud_workspace"):
        res = PROFILE.get("resources", {})
        return {
            "cpu_pct": round(15 + 10 * (wave + 1), 1),
            "mem_used_mb": int(res.get("memory_mb", 1024) * 0.4),
            "disk_used_gb": round(res.get("storage_gb", 8) * 0.3, 1),
            "processes": 120,
        }
    if DEVICE_TYPE in ("phone", "tablet"):
        return {"battery": 73, "screen_on": False, "on_wifi": _ONLINE}
    if DEVICE_TYPE in ("router", "edge_gateway"):
        return {"clients": len(PROFILE.get("tags", [])) + 4, "uplink_mbps": 300, "wan_up": True}
    return {"ok": True}


class Handler(BaseHTTPRequestHandler):
    server_version = "localinfra-device/0.1"

    def log_message(self, *args) -> None:  # quiet logs
        pass

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _offline_response(self) -> bool:
        if not _ONLINE:
            self._send(503, {"error": "device offline", "device": DEVICE_ID})
            return True
        return False

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        if path == "/health":
            # /health always answers so monitors can observe down-ness explicitly.
            self._send(200, {
                "device": DEVICE_ID,
                "status": "up" if _ONLINE else "down",
                "online": _ONLINE,
                "uptime_s": round(time.monotonic() - START, 1),
            })
            return
        if self._offline_response():
            return
        if path == "/meta":
            self._send(200, PROFILE)
        elif path == "/state":
            self._send(200, {"device": DEVICE_ID, "type": DEVICE_TYPE, "telemetry": _telemetry()})
        elif path == "/storage":
            with _STORAGE_LOCK:
                self._send(200, {"device": DEVICE_ID, "blobs": list(_STORAGE)})
        elif path == "/":
            self._send(200, {"device": DEVICE_ID, "type": DEVICE_TYPE,
                             "endpoints": ["/meta", "/health", "/state", "/storage"]})
        else:
            self._send(404, {"error": "not found", "path": path})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        if self._offline_response():
            return
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            self._send(400, {"error": "invalid json"})
            return
        if path == "/storage":
            blob = {
                "key": body.get("key") or f"blob-{int(time.time())}",
                "origin": body.get("origin", "unknown"),
                "size": int(body.get("size", len(str(body.get("data", ""))))),
                "ts": time.time(),
            }
            with _STORAGE_LOCK:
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
        topic = f"localinfra/{DEVICE_ID}/state"
        while True:
            if _ONLINE:
                client.publish(topic, json.dumps(_telemetry()))
            time.sleep(10)

    threading.Thread(target=loop, daemon=True).start()


def main() -> None:
    threading.Thread(target=_flapper, daemon=True).start()
    _maybe_start_mqtt()
    server = ThreadingHTTPServer(("0.0.0.0", 8080), Handler)  # noqa: S104
    print(f"[{DEVICE_ID}] {DEVICE_TYPE} simulator listening on :8080 "
          f"(reliability={RELIABILITY}, intermittent={INTERMITTENT})", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
