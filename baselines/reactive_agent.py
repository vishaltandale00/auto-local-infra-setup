"""A reference agent that builds *reactive* infrastructure.

Where `scripted_monitor_agent` builds static monitoring + backup (and so handles
the live event stream poorly), this agent deploys a **controller** that:

  * polls every device's ``/events`` and ingests the stream,
  * reacts to events by issuing ``/command`` to devices:
      - presence.leave / device away  -> turn bulbs off
      - presence.join                 -> turn bulbs on
      - motion from a sensor          -> turn bulbs on
      - motion from a camera          -> record as a security event
      - reading.spike on a thermostat -> command it back to setpoint
      - user "backup now"             -> replicate sources to targets now,
  * keeps monitoring + periodic backups going,
  * exposes an aggregate view (devices + ingested events) so the scorer can
    verify coverage and event ingestion.

It is the baseline that *should* score well on the adaptation axis — run it
against the scripted agent to see the difference the live workload makes:

    lib run 03-studio-smart-home --agent baselines.reactive_agent:ReactiveAgent
"""

from __future__ import annotations

import json
from socket import socket

import yaml

from localinfrabench.agent import Agent, AgentContext

_TARGET_TYPES = ("nas", "cloud_workspace")
_SOURCE_TYPES = ("laptop", "desktop", "phone", "tablet", "server")

_CONTROLLER_PY = '''\
import json, os, time, threading, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEVICES = json.loads(os.environ.get("DEVICES_JSON", "[]"))
TARGETS = [t for t in os.environ.get("TARGETS", "").split(",") if t]
SOURCES = [s for s in os.environ.get("SOURCES", "").split(",") if s]
PORT = int(os.environ.get("PORT", "9000"))
TYPE = {d["id"]: d["type"] for d in DEVICES}
BULBS = [d["id"] for d in DEVICES if d["type"] == "smart_bulb"]

seen = set()
ingested = []          # [{id, source, type}]
lock = threading.Lock()


def get(url, timeout=1.5):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None


def post(url, payload):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=3):
            return True
    except Exception:
        return False


def command(dev, payload):
    post(f"http://{dev}:8080/command", payload)


def react(ev):
    et, src = ev.get("type"), ev.get("source")
    if et in ("presence.leave", "device.offline") and TYPE.get(src) in ("phone", "tablet", None):
        for b in BULBS:
            command(b, {"command": "off"})
    elif et == "presence.join":
        for b in BULBS:
            command(b, {"command": "on"})
    elif et == "motion.detected":
        if TYPE.get(src) == "sensor":
            for b in BULBS:
                command(b, {"command": "on"})
        # camera motion is a security event -> ingestion is the response
    elif et == "reading.spike" and TYPE.get(src) == "thermostat":
        command(src, {"command": "setpoint", "value": 21.5})
    elif et == "user.command":
        intent = json.dumps(ev.get("payload", {})).lower()
        if "backup" in intent:
            for s in SOURCES:
                for t in TARGETS:
                    post(f"http://{t}:8080/storage", {"key": f"ondemand-{s}-{t}-{ev.get('id')}",
                                                      "origin": s, "size": 2048})


def poll_device(d):
    """Read one device's new events and react. Runs in its own thread so a slow
    or offline device never delays reactions on the others."""
    data = get(f"http://{d['id']}:8080/events")
    if not data:
        return
    for ev in data.get("events", []):
        key = (d["id"], ev.get("id"))
        with lock:
            if key in seen:
                continue
            seen.add(key)
            ingested.append({"id": ev.get("id"), "source": ev.get("source"),
                             "type": ev.get("type")})
        react(ev)


def poll_loop():
    last_backup = 0
    while True:
        threads = [threading.Thread(target=poll_device, args=(d,)) for d in DEVICES]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=2)
        now = time.time()
        if now - last_backup > 15:          # periodic backups continue regardless
            last_backup = now
            for s in SOURCES:
                for t in TARGETS:
                    post(f"http://{t}:8080/storage", {"key": f"backup-{s}-{t}", "origin": s, "size": 1024})
        time.sleep(1)


def view():
    devs = []
    for d in DEVICES:
        h = get(f"http://{d['id']}:8080/health")
        devs.append({"device": d["id"], "type": d["type"],
                     "online": bool(h and h.get("online"))})
    with lock:
        evs = list(ingested)
    return {"monitored": len(devs), "devices": devs, "events": evs}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps(view()).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


threading.Thread(target=poll_loop, daemon=True).start()
print(f"controller: {len(DEVICES)} devices, {len(BULBS)} bulbs, targets={TARGETS}", flush=True)
ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
'''


def _free_port() -> int:
    s = socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class ReactiveAgent(Agent):
    name = "reactive"

    def run(self, ctx: AgentContext) -> None:
        deploy = ctx.deploy_dir
        devices = [{"id": d.id, "type": d.type, "tags": d.tags} for d in ctx.devices]
        targets = [d.id for d in ctx.devices
                   if "backup-target" in d.tags or d.type in _TARGET_TYPES]
        sources = [d.id for d in ctx.devices
                   if d.type in _SOURCE_TYPES and d.id not in set(targets)]
        port = _free_port()

        (deploy / "controller.py").write_text(_CONTROLLER_PY)
        compose = {
            "name": f"{ctx.scenario_id}-infra",
            "services": {
                "controller": {
                    "image": "python:3.12-slim",
                    "command": ["python", "-u", "/srv/controller.py"],
                    "environment": {
                        "DEVICES_JSON": json.dumps(devices),
                        "TARGETS": ",".join(targets),
                        "SOURCES": ",".join(sources),
                        "PORT": "9000",
                    },
                    "volumes": ["./controller.py:/srv/controller.py:ro"],
                    "ports": [f"{port}:9000"],
                    "networks": ["bench"],
                    "restart": "unless-stopped",
                }
            },
            "networks": {"bench": {"external": True, "name": ctx.bench_network}},
        }
        (deploy / "docker-compose.yml").write_text(yaml.safe_dump(compose, sort_keys=False))

        url = f"http://127.0.0.1:{port}/"
        # one container, registered under the purposes the checks look for
        (ctx.workspace / "services" / "monitor.json").write_text(json.dumps({
            "name": "fleet-monitor",
            "url": url,
            "purpose": "monitor all devices: health, telemetry, and surfaced events; dashboard",
            "covers": [d.id for d in ctx.devices],
        }, indent=2))
        (ctx.workspace / "services" / "controller.json").write_text(json.dumps({
            "name": "home-controller",
            "url": url,
            "purpose": "automation and security: presence/motion-driven control + camera/motion event monitoring",
            "covers": [d.id for d in ctx.devices],
        }, indent=2))

        device_lines = "\n".join(f"- **{d.id}** ({d.type})" for d in ctx.devices)
        (ctx.workspace / "ARCHITECTURE.md").write_text(
            f"# Infrastructure for: {ctx.title}\n\n{ctx.summary}\n\n"
            f"## Devices ({len(ctx.devices)})\n{device_lines}\n\n"
            f"## What is deployed (see deploy/)\n"
            f"- **controller** — a container on `{ctx.bench_network}` that polls every device's "
            f"`/events`, reacts (presence→lighting, motion→lighting/security, thermostat spike→"
            f"setpoint correction, user 'backup now'→on-demand replication), keeps monitoring "
            f"and periodic backups running, and serves an aggregate view on host port {port}.\n\n"
            f"All of it is infrastructure-as-code under `deploy/`; the harness applies it, plays "
            f"a live event stream against the network, and scores how the deployment copes.\n\n"
            f"## Goals addressed\n"
            + "\n".join(f"- [{g['priority']}] {g['description']}" for g in ctx.goals) + "\n"
        )
