# Inverter Info to Apple Home

Renders a Deye-style power-flow diagram (Solar · Grid · Home · Battery around a
central inverter) from your existing Home Assistant sensors and exposes it as a
**camera entity** you can bridge to **Apple Home** via HomeKit.

- No Docker, no token, no extra port — reads HA state directly, renders in-process.
- Each role accepts multiple summed entities (e.g. two MPPT strings → total solar).
- Optional extras: voltages, today's totals, inverter state/fault/temp, battery
  temp, grid-connected sensor, and a power-outage schedule panel.
- Last-good-per-role fallback so one flaky sensor never blanks the diagram.

Add the integration, pick your sensors in the config flow, then add the camera
to your HomeKit bridge.
