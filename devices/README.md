# Device simulator

Every emulated device in every scenario runs the same image — the **device
simulator** in `base/` — and takes on a personality from the `DEVICE_PROFILE`
environment variable that the harness injects (see `localinfrabench/compose.py`).

## Build

```bash
docker build -t localinfra/device:latest devices/base
```

`make build-device` does the same.

## Control API

Reachable from the host at `http://127.0.0.1:<mapped-port>` (the harness prints
the port map; `lib render <scenario>` lists them).

| Method | Path       | Purpose |
| ------ | ---------- | ------- |
| GET    | `/meta`    | The device profile: type, capabilities, resources, tags. |
| GET    | `/health`  | `{status, online, uptime_s}` — answers even when the device is "offline" so monitors can observe down-ness. |
| GET    | `/state`   | Device-type-specific live telemetry. |
| GET    | `/storage` | `{"blobs": [...]}` — durable blobs stored on the device. |
| POST   | `/storage` | Store a blob `{key, origin?, size?, data?}` (used to verify backups/sync). |

## Conditions the profile drives

- `connectivity.reliability` < 1.0 → the device flaps offline; `/health` reports
  `online: false` and other endpoints return `503` while down.
- `connectivity.intermittent: true` → the device leaves and rejoins the network
  in stretches (think a phone going out of WiFi range).
- IoT types (`smart_bulb`, `thermostat`, `sensor`, `camera`, `speaker`) emit
  telemetry on `/state` and publish to MQTT when a broker is present.

## Custom devices

Point a device's `emulation.image` (or `emulation.build`) at your own image to
model something the base simulator can't. As long as it answers `/health`, the
harness will wait for it and the rest of the pipeline works.
