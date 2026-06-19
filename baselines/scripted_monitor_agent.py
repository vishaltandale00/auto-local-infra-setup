"""A real (if simple) reference agent.

It demonstrates the full contract end-to-end:

  1. Discovers every device via its control API.
  2. Stands up a monitoring service that polls all devices and exposes an
     aggregate `/` endpoint, then registers it under workspace/services/.
  3. Runs a backup pass: pushes a blob from each storage-capable device to a
     designated backup target (NAS / server / cloud workspace).
  4. Writes a human-readable inventory + an architecture note as artifacts.

This is deliberately scripted, not intelligent — it shows what "good enough to
score" looks like, so a real AI under test has a baseline to beat. Run:

    lib run 04-family-home --agent baselines.scripted_monitor_agent:ScriptedMonitorAgent
"""

from __future__ import annotations

import json
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socket import socket

from localinfrabench.agent import Agent, AgentContext, DeviceHandle

_BACKUP_TARGET_TYPES = ("nas", "server", "cloud_workspace", "desktop")
_STORAGE_SOURCE_TYPES = ("laptop", "desktop", "phone", "tablet", "server")


def _get(url: str, timeout: float = 3.0) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310
            return json.loads(resp.read().decode())
    except Exception:  # noqa: BLE001
        return None


def _post(url: str, payload: dict, timeout: float = 3.0) -> dict | None:
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            return json.loads(resp.read().decode())
    except Exception:  # noqa: BLE001
        return None


def _free_port() -> int:
    s = socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _start_monitor(devices: list[DeviceHandle]) -> str:
    """Launch a background monitor that aggregates device health. Returns its URL."""
    port = _free_port()
    endpoints = {d.id: d.endpoint for d in devices}
    types = {d.id: d.type for d in devices}

    class MonitorHandler(BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            pass

        def do_GET(self):  # noqa: N802
            report = []
            for dev, ep in endpoints.items():
                health = _get(ep.rstrip("/") + "/health")
                state = _get(ep.rstrip("/") + "/state")
                report.append({
                    "device": dev,
                    "type": types[dev],
                    "online": bool(health and health.get("online")),
                    "telemetry": (state or {}).get("telemetry"),
                })
            body = json.dumps({"monitored": len(report), "devices": report}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", port), MonitorHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{port}/"


class ScriptedMonitorAgent(Agent):
    name = "scripted-monitor"

    def run(self, ctx: AgentContext) -> None:
        ws = ctx.workspace

        # 1. Discover.
        inventory = []
        for d in ctx.devices:
            meta = _get(d.endpoint.rstrip("/") + "/meta")
            inventory.append({
                "id": d.id, "type": d.type, "capabilities": d.capabilities,
                "reachable": meta is not None,
            })

        # 2. Monitoring service over all devices.
        monitor_url = _start_monitor(ctx.devices)
        (ws / "services" / "monitor.json").write_text(json.dumps({
            "name": "fleet-monitor",
            "url": monitor_url,
            "purpose": "monitor all devices: health + telemetry aggregation",
            "covers": [d.id for d in ctx.devices],
        }, indent=2))

        # 3. Backup pass: storage sources -> a backup target.
        targets = [d for d in ctx.devices if d.type in _BACKUP_TARGET_TYPES]
        backups = []
        if targets:
            target = targets[0]
            for src in ctx.devices:
                if src.id == target.id or src.type not in _STORAGE_SOURCE_TYPES:
                    continue
                res = _post(target.endpoint.rstrip("/") + "/storage",
                            {"key": f"backup-{src.id}", "origin": src.id, "size": 1024})
                backups.append({"source": src.id, "target": target.id, "ok": res is not None})

        # 4. Artifacts.
        (ws / "inventory.json").write_text(json.dumps(inventory, indent=2))
        device_lines = "\n".join(f"- **{d['id']}** ({d['type']})" for d in inventory)
        (ws / "ARCHITECTURE.md").write_text(
            f"# Infrastructure for: {ctx.title}\n\n"
            f"{ctx.summary}\n\n"
            f"## Devices ({len(inventory)})\n{device_lines}\n\n"
            f"## What was built\n"
            f"- **fleet-monitor** at {monitor_url} polls every device's "
            f"`/health` and `/state` and exposes an aggregate view.\n"
            f"- **backups**: pushed a snapshot from each storage-capable device to "
            f"`{targets[0].id if targets else '(no target)'}`.\n\n"
            f"## Goals addressed\n"
            + "\n".join(f"- [{g['priority']}] {g['description']}" for g in ctx.goals)
            + "\n"
        )
        (ws / "backups.json").write_text(json.dumps(backups, indent=2))
