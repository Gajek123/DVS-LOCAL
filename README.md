# DVS Local

**DVS cameras in Home Assistant, fully local.**

![version](https://img.shields.io/badge/version-0.5.0-blue) ![HA](https://img.shields.io/badge/Home%20Assistant-2025.1%2B-41BDF5) ![HACS](https://img.shields.io/badge/HACS-custom-orange) ![IoT class](https://img.shields.io/badge/IoT-local-green)

🇵🇱 [Wersja polska](README.pl.md)

A Home Assistant custom integration for **DVS** IP cameras (and related OEM cameras running Hi3510 firmware). It controls illumination and infrared, shows the picture, receives **real-time motion** and lets you adjust the camera's own motion detection straight from HA. No cloud, vendor app, MQTT or browser plugins.

## Features

### 💡 Illumination and infrared
- **Night illumination**: Normal, Full color, Smart.
- **Infrared**: auto, on, off (in Normal mode, as in the camera's web panel).
- **Illumination timeout** (5–300 s) and **IR filter switching threshold**.
- Every change is confirmed by reading the camera back. The integration never reports success if the camera did not keep the setting.

### 🏃 Motion detection
- **Motion** entity fed by ONVIF events pushed by the camera, reacting within about a second.
- **Motion hold** (15 s by default): the entity stays `on` during continuous motion, and every new event extends it.
- **Control the camera's detection from HA**:
  - **Motion detection**: on/off,
  - **Motion detection sensitivity**: 1–100,
  - **Detection type**: any motion, person, person or vehicle, person or pet, person/vehicle/pet (on-camera object recognition, so e.g. moving trees do not trigger the entity).
- ONVIF PullPoint for cameras that support it, with automatic fallback to push.
- Workaround for a known DVS firmware bug: a short callback address that does not crash the camera's ONVIF service.
- Recovers on its own after a camera or HA restart, and raises an entry in **Settings → Repairs** when the camera's ONVIF service stops responding.

### 🎯 Pan/tilt (PTZ), only on PTZ cameras
- Step buttons: up, down, left, right, zoom in/out, home, horizontal and vertical patrol, stop.
- **Movement speed** (1–63) and **step time** (0.1–5 s).
- **Saved positions 1–16**: go to a position, save the current view under a number, delete a position. Numbers match the camera's web panel.
- Fixed (bullet) cameras get none of these entities; detection uses the model code and can be overridden in the options.

### 📷 Picture
- **Live view** entity: JPEG snapshot plus RTSP stream (sub or main), or snapshot-only mode.

### 🩺 Diagnostics
- Sensors: model, firmware, hardware version, SD card status.
- Camera connection and motion event connection with readable cause codes (`connection_refused`, `authentication_failed`, `callback_url_too_long` and more).
- Downloadable diagnostics without passwords, IP addresses or the webhook URL.

### 🔍 Adapts to the model
There is no model list. At startup the integration probes which functions the camera actually supports and creates only those entities. Each camera is added separately with its own address and credentials, and each has an independent connection.

## Entities

| Entity | Type | Values |
|---|---|---|
| Night illumination | `select` | `normal`, `full_color`, `smart` |
| Infrared | `select` | `auto`, `on`, `off` |
| Detection type | `select` | `all`, `human`, `human_vehicle`, `human_pet`, `human_vehicle_pet` |
| Illumination timeout | `number` | 5–300 s |
| IR filter switching threshold | `number` | 1–1024 |
| Motion detection sensitivity | `number` | 1–100 |
| Motion detection | `switch` | on / off |
| Motion | `binary_sensor` | `on` / `off` |
| Camera connection, Motion event connection | `binary_sensor` | diagnostic |
| Model, Firmware, Hardware version, SD card status | `sensor` | diagnostic |
| Live view | `camera` | JPEG / RTSP |
| Pan up/down/left/right, Zoom in/out, Home position, Horizontal/Vertical patrol, Stop movement, Save/Delete position | `button` | PTZ cameras only |
| Movement speed, Movement step time, Position number to save | `number` | PTZ cameras only |
| Go to position | `select` | `1`–`16`, PTZ cameras only |

## Installation

### HACS (custom repository)
1. HACS → **Integrations** → ⋮ → **Custom repositories** → add this repository's URL, category **Integration**.
2. Install **DVS Local** and restart Home Assistant.

### Manual
1. Copy `custom_components/dvs_local` to `config/custom_components/dvs_local`.
2. Restart Home Assistant.

### Setup
1. **Settings → Devices & services → Add integration → DVS Local**.
2. Enter the IP or hostname (without `http://`), HTTP port (80 by default), username and password.
3. Motion requires ONVIF to be enabled in the camera. The integration reads the port and authentication setting itself.
4. Options (**Configure**): receive motion, motion source (`auto` / `pullpoint` / `push`), motion hold, PTZ controls (`auto` / `on` / `off`), local HA address for push, ONVIF port, view type.

## Automation example

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.camera_motion
    to: "on"
actions:
  - action: select.select_option
    target:
      entity_id: select.camera_night_illumination
    data:
      option: full_color
```

## Tested cameras

| | Bullet camera | PTZ camera |
|---|---|---|
| Model | `C6F0SoZ3N0PoL2` | `C6F0SgZ0N0PmL2` |
| Firmware | `V30.11.5.16.3-20241105` | `V21.11.71.11.1-20230718` |

Home Assistant 2026.11. Other cameras exposing `/web/cgi-bin/hi3510/param.cgi` should work, but the DVS brand alone does not guarantee every model is compatible.

## Good to know

- **Do not combine with the built-in ONVIF integration.** It uses a callback address longer than 100 characters, which crashes the ONVIF service of DVS cameras on the first motion event (until the camera is restarted).
- The camera restarts itself after detection settings change (about 30 s). The integration only sends settings that actually change and reconnects on its own.
- The camera sends only motion events directly to HA, on the local network. The webhook accepts them only from that camera's IP address.
- HTTP Basic (CGI) and WS-Security (ONVIF) are supported. HTTPS and HTTP Digest are not.
- H.265 streams do not play in every browser; choose the `snapshot` view in that case.

## Troubleshooting

| Symptom | What to do |
|---|---|
| **Motion** unavailable, `connection_refused` | The camera's ONVIF service has stopped. Restart the camera and make sure the built-in ONVIF integration is not attached to it |
| `callback_url_too_long` | Enter a shorter local HA address in the options (e.g. IP instead of hostname) |
| `authentication_failed` | Check the credentials (integration menu → **Reconfigure**) |
| **Motion** is `unknown` | Connected, but the camera has not reported motion yet |

Cause codes and history (in Polish): [CHANGELOG.md](CHANGELOG.md), [UPDATE_0.5.0.md](UPDATE_0.5.0.md), [UPDATE_0.4.2.md](UPDATE_0.4.2.md), [UPDATE_0.4.1.md](UPDATE_0.4.1.md), [UPDATE_0.4.0.md](UPDATE_0.4.0.md).

## Development

```sh
python -m pip install -r requirements-test.txt
python -m pytest tests -q
```

91 tests run against local servers that simulate the camera's CGI and ONVIF services, without installing Home Assistant.
