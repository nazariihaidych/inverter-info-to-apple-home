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
   - **Extras (optional):** voltages, today's totals, inverter state/fault/temp,
     battery temp, grid-connected binary sensor, outage schedule.
5. If an arrow points the wrong way, enable **Invert battery** / **Invert grid**
   in the integration's **Configure** (options) screen.

> Power sensors may report in **W** or **kW**; both are handled via each entity's
> `unit_of_measurement`.

---

## Show it in Apple Home

Add the created camera (default **Inverter Power Flow**) to the **HomeKit Bridge**
integration (or a dedicated HomeKit accessory), then open **Apple Home**. Apple
Home shows the rendered frame as a camera tile/snapshot; the HA live view
animates the flow comets.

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
