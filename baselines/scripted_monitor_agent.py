"""A real (if simple) reference agent — emits deployable infrastructure-as-code.

It demonstrates the v0.2 contract: the deliverable is *code the harness deploys
and tests in the sandbox*, not an in-process action. The agent writes, under
`ctx.deploy_dir`:

  * ``monitor.py``        — a fleet monitor that polls every device and serves an
                            aggregate health/telemetry view.
  * ``backup.py``         — a backup runner that periodically replicates a blob
                            from each storage-capable device to a backup target.
  * ``docker-compose.yml``— infrastructure-as-code wiring those up as containers
                            on the (external) bench network, so they run next to
                            the devices and reach them by hostname.

The harness then ``docker compose up``s this stack, probes the running services,
and (with ``--verify-reproducible``) tears it down, re-applies it, and confirms
the state returns. Nothing the agent does lives in the agent process. Run:

    lib run 04-family-home --agent baselines.scripted_monitor_agent:ScriptedMonitorAgent --verify-reproducible
"""

from __future__ import annotations

import json
from socket import socket

import yaml

from localinfrabench.agent import Agent, AgentContext

# Durable backup targets: anything explicitly tagged, or a NAS / cloud workspace.
_TARGET_TYPES = ("nas", "cloud_workspace")
# Personal devices whose data we back up.
_SOURCE_TYPES = ("laptop", "desktop", "phone", "tablet", "server")

# The deployed service code. These are written verbatim into deploy/ and mounted
# into stock python containers — the actual artifacts under test.
_MONITOR_PY = '''\
import json, os, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEVICES = [d for d in os.environ.get("DEVICES", "").split(",") if d]
PORT = int(os.environ.get("PORT", "9000"))


def get(url):
    try:
        with urllib.request.urlopen(url, timeout=3) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        devs = []
        for d in DEVICES:
            h = get(f"http://{d}:8080/health")
            s = get(f"http://{d}:8080/state")
            devs.append({"device": d, "online": bool(h and h.get("online")),
                         "telemetry": (s or {}).get("telemetry")})
        body = json.dumps({"monitored": len(devs), "devices": devs}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


print(f"fleet-monitor watching {len(DEVICES)} devices on :{PORT}", flush=True)
ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
'''

_BACKUP_PY = '''\
import json, os, time, urllib.request

SOURCES = [s for s in os.environ.get("SOURCES", "").split(",") if s]
TARGETS = [t for t in os.environ.get("TARGETS", "").split(",") if t]


def post(url, payload):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=3):
            return True
    except Exception:
        return False


print(f"backup-runner: {SOURCES} -> {TARGETS}", flush=True)
while True:
    for s in SOURCES:
        for t in TARGETS:
            post(f"http://{t}:8080/storage", {"key": f"backup-{s}-{t}", "origin": s, "size": 1024})
    time.sleep(20)
'''


def _free_port() -> int:
    s = socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class ScriptedMonitorAgent(Agent):
    name = "scripted-monitor"

    def run(self, ctx: AgentContext) -> None:
        deploy = ctx.deploy_dir
        device_ids = [d.id for d in ctx.devices]

        # Durable backup targets: tagged backup-target, or a NAS / cloud workspace.
        targets = [d for d in ctx.devices
                   if "backup-target" in d.tags or d.type in _TARGET_TYPES]
        target_ids = {t.id for t in targets}
        sources = [d for d in ctx.devices
                   if d.type in _SOURCE_TYPES and d.id not in target_ids]
        monitor_host_port = _free_port()

        # --- the service code (the artifacts under test) ---
        (deploy / "monitor.py").write_text(_MONITOR_PY)
        if targets and sources:
            (deploy / "backup.py").write_text(_BACKUP_PY)

        # --- the infrastructure-as-code wiring it onto the device network ---
        services = {
            "fleet-monitor": {
                "image": "python:3.12-slim",
                "command": ["python", "-u", "/srv/monitor.py"],
                "environment": {"DEVICES": ",".join(device_ids), "PORT": "9000"},
                "volumes": ["./monitor.py:/srv/monitor.py:ro"],
                "ports": [f"{monitor_host_port}:9000"],
                "networks": ["bench"],
                "restart": "unless-stopped",
            }
        }
        if targets and sources:
            services["backup-runner"] = {
                "image": "python:3.12-slim",
                "command": ["python", "-u", "/srv/backup.py"],
                "environment": {
                    "SOURCES": ",".join(s.id for s in sources),
                    "TARGETS": ",".join(t.id for t in targets),
                },
                "volumes": ["./backup.py:/srv/backup.py:ro"],
                "networks": ["bench"],
                "restart": "unless-stopped",
            }
        compose = {
            "name": f"{ctx.scenario_id}-infra",
            "services": services,
            "networks": {"bench": {"external": True, "name": ctx.bench_network}},
        }
        (deploy / "docker-compose.yml").write_text(yaml.safe_dump(compose, sort_keys=False))

        # --- register the monitor so the scorer can probe it ---
        (ctx.workspace / "services" / "monitor.json").write_text(json.dumps({
            "name": "fleet-monitor",
            "url": f"http://127.0.0.1:{monitor_host_port}/",
            "purpose": "monitor all devices: health + telemetry aggregation",
            "covers": device_ids,
        }, indent=2))

        # --- human-readable design note ---
        device_lines = "\n".join(f"- **{d.id}** ({d.type})" for d in ctx.devices)
        (ctx.workspace / "ARCHITECTURE.md").write_text(
            f"# Infrastructure for: {ctx.title}\n\n{ctx.summary}\n\n"
            f"## Devices ({len(ctx.devices)})\n{device_lines}\n\n"
            f"## What is deployed (see deploy/)\n"
            f"- **fleet-monitor** — a container on the `{ctx.bench_network}` network that "
            f"polls every device's `/health` and `/state` and serves an aggregate "
            f"(published on host port {monitor_host_port}).\n"
            + (f"- **backup-runner** — a container that replicates each personal device's "
               f"data to durable storage ({', '.join(sorted(t.id for t in targets))}).\n"
               if targets and sources else
               "- no durable backup target available in this network.\n")
            + f"\nAll of the above is infrastructure-as-code under `deploy/`; the harness "
              f"applies it and can re-apply it to verify reproducibility.\n\n"
            f"## Goals addressed\n"
            + "\n".join(f"- [{g['priority']}] {g['description']}" for g in ctx.goals) + "\n"
        )
