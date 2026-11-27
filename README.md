# Inverter Info to Apple Home

A Home Assistant **custom integration** that renders a Deye-style power-flow
diagram from your existing HA sensors and exposes it as a **camera entity**.
Point the HomeKit integration at that camera and the diagram shows up in
**Apple Home** — a live, glanceable dashboard of solar / battery / grid / home.

```
your HA sensors ──> Inverter Info camera entity ──> HomeKit ──> Apple Home
```

[![Validate](https://github.com/nazariihaidych/inverter-info-to-apple-home/actions/workflows/validate.yml/badge.svg)](https://github.com/nazariihaidych/inverter-info-to-apple-home/actions/workflows/validate.yml)

This is the integration-native successor to the standalone Docker/MJPEG app:
no container, no long-lived token, no extra port. The integration reads HA
state directly and renders in-process with Pillow.

![power flow](docs/example.jpg)

---

## What it shows

- Four nodes — **Solar · Grid · Home · Battery** — around a central **inverter** hub,
  connected by animated flow lines whose comets show power direction.
- Battery **SOC bar**, grid **import/export** status with a direction arrow,
  per-node **voltage pills** (colour-banded), inverter **state + fault** ring,
  inverter and battery **temperature** pills, and **today's** solar / import / load totals.
- An optional **power-outage schedule** panel above the Grid node (e.g. Svitlo Yeah):
  when power goes off / comes back, with duration.
- A freshness indicator; data falls back to the last-good value per role so a
  single flaky sensor never blanks the whole diagram.

Everything beyond the four core power roles is **optional** — leave a field
blank in the config flow and that bit is simply hidden.

---

## Install via HACS

1. In HACS → **⋮ → Custom repositories**, add this repo's URL with category
   **Integration**.
2. Install **Inverter Info to Apple Home**, then restart Home Assistant.
3. **Settings → Devices & Services → Add Integration → Inverter Info to Apple Home**.
4. In the config flow, pick your sensors:
   - **Core:** Solar, Battery, Battery SOC, Grid, Home power. Each role accepts
     **multiple** entities (summed — e.g. `sensor.pv1 + sensor.pv2`).
   - **Display names (optional):** rename the title and the Solar/Grid/Home/Battery
     labels — e.g. translate them. Leave a field blank to hide that label.
   - **Extras (optional):** voltages, today's totals, inverter state/fault/temp,
     battery temp, grid-connected binary sensor, outage schedule.
5. If an arrow points the wrong way, enable **Invert battery** / **Invert grid**
   in the integration's **Configure** (options) screen.

> Power sensors may report in **W** or **kW**; both are handled via each entity's
> `unit_of_measurement`.

---

## Show it in Apple Home

Add the created camera (default **Inverter Power Flow**) to HomeKit, then open
**Apple Home**.

HomeKit cameras are streaming devices: HA runs **ffmpeg** against the camera's
stream source and transcodes to H.264. This integration publishes a token-free
local MJPEG endpoint and exposes it as the camera's `stream_source`, so ffmpeg
has something to pull — no Generic Camera middleman needed. MJPEG can't be
stream-copied, so set `video_codec: libx264`:

```yaml
# configuration.yaml
homekit:
  - name: Inverter Flow HA        # a name not used by any existing accessory
    port: 21082                   # a free port
    mode: accessory               # a camera pairs best as its own accessory
    filter:
      include_entities:
        - camera.inverter_power_flow
    entity_config:
      camera.inverter_power_flow:
        video_codec: libx264      # MJPEG → H.264 (can't be "copy")
        support_audio: false
        max_fps: 2
        max_width: 1280
        max_height: 720
```

Restart HA, then scan the pairing QR in **Apple Home → Add Accessory**. The
diagram appears as a camera tile; the HA live view also animates the flow comets.

**Requirements / gotchas**
- **ffmpeg must be available** (built into HA OS / the official Container image).
- If a pairing attempt failed before, remove the half-added accessory from Apple
  Home and delete the HomeKit entry in HA before retrying ("can't be added").
- "Camera can't be reached" means ffmpeg got no stream — check that ffmpeg exists
  and that HA's HTTP port isn't TLS-only on `127.0.0.1` (see note in `camera.py`).

---

## Notes

- Rendering uses **Pillow** (already shipped with Home Assistant) and bundled
  **DejaVu Sans** fonts, so it works across HA OS / Container / Core installs.
- `stale_seconds` controls when the diagram switches to the grey **NO DATA**
  state; `stream_fps` sets the live-view frame rate.
- All rendering runs in HA's executor, so the event loop is never blocked.

Ported from the standalone `app.py` MJPEG camera; the drawing code is unchanged —
only the data source (now direct HA state) and the delivery (now a camera
entity) differ.
