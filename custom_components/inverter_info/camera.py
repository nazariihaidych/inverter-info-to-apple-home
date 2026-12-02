"""Camera platform: renders the inverter power-flow diagram from HA sensors."""
from __future__ import annotations

import asyncio
import time

from aiohttp import web
from homeassistant.components.camera import Camera
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event

from . import render
from .const import (
    CONF_BG_COLOR,
    CONF_INVERT_BATT,
    CONF_INVERT_GRID,
    CONF_LANG,
    CONF_NAME,
    CONF_STALE_SECONDS,
    CONF_STREAM_FPS,
    CONF_THEME,
    DEFAULT_BG_COLOR,
    DEFAULT_LANG,
    DEFAULT_NAME,
    DEFAULT_STALE_SECONDS,
    DEFAULT_STREAM_FPS,
    DEFAULT_THEME,
    DOMAIN,
    EXTRA_KEYS,
    LABEL_FIELDS,
    ROLE_KEYS,
)


def _bg_hex(raw) -> str:
    """Normalise a stored background colour to '#rrggbb'.

    The config flow saves the native colour picker's [r, g, b] list; older
    entries may hold a '#rrggbb' string. Anything unparseable falls back to the
    default so a frame never fails over a colour."""
    if isinstance(raw, (list, tuple)) and len(raw) == 3:
        try:
            return "#{:02x}{:02x}{:02x}".format(*(int(c) & 0xFF for c in raw))
        except (TypeError, ValueError):
            return DEFAULT_BG_COLOR
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return DEFAULT_BG_COLOR


class NoState(Exception):
    """A sensor exists but has no usable numeric state (unavailable/unknown)."""


def _to_watts(raw, unit):
    """Parse a HA state string to watts; kW is scaled, bad states raise NoState."""
    raw = str(raw).strip()
    if raw.lower() in ("", "unavailable", "unknown", "none"):
        raise NoState(repr(raw))
    try:
        v = float(raw)
    except ValueError as err:
        raise NoState(repr(raw)) from err
    return v * 1000 if unit == "kW" else v


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the inverter-flow camera from a config entry."""
    async_add_entities([InverterFlowCamera(entry)])


class InverterFlowCamera(Camera):
    """A locally-rendered MJPEG camera showing the inverter power flow."""

    _attr_has_entity_name = False
    _attr_icon = "mdi:transmission-tower"

    def __init__(self, entry: ConfigEntry) -> None:
        super().__init__()
        data = {**entry.data, **entry.options}
        self._entry = entry
        self._attr_name = data.get(CONF_NAME, DEFAULT_NAME)
        self._attr_unique_id = entry.entry_id
        self.content_type = "image/jpeg"

        # role -> list of entity_ids (summed); extra_key -> single entity_id
        self._roles: dict[str, list[str]] = {
            role: list(data.get(role, []) or []) for role in ROLE_KEYS
        }
        self._extras: dict[str, str] = {
            key: data[key] for key in EXTRA_KEYS if data.get(key)
        }
        # editable on-diagram labels (fall back to the English defaults)
        self._labels = {
            rkey: data.get(ckey, default)
            for ckey, (rkey, default) in LABEL_FIELDS.items()
        }
        self._invert_batt = bool(data.get(CONF_INVERT_BATT, False))
        self._invert_grid = bool(data.get(CONF_INVERT_GRID, False))
        self._theme = data.get(CONF_THEME, DEFAULT_THEME) or DEFAULT_THEME
        self._lang = data.get(CONF_LANG, DEFAULT_LANG) or DEFAULT_LANG
        self._bg = _bg_hex(data.get(CONF_BG_COLOR, DEFAULT_BG_COLOR))
        self._stale_seconds = float(data.get(CONF_STALE_SECONDS, DEFAULT_STALE_SECONDS))
        self._fps = float(data.get(CONF_STREAM_FPS, DEFAULT_STREAM_FPS)) or DEFAULT_STREAM_FPS

        self._last_good: dict[str, float] = {}   # last-good value per role
        self._last_ts: float = 0.0               # epoch of last good refresh

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=self._attr_name,
            manufacturer="Inverter Info to Apple Home",
            model="Power-flow camera",
        )

    @property
    def _all_entity_ids(self) -> list[str]:
        ids = {e for eids in self._roles.values() for e in eids}
        ids |= set(self._extras.values())
        return sorted(ids)

    async def async_added_to_hass(self) -> None:
        """Re-render when any watched entity changes (keeps snapshots fresh)."""
        # expose this camera to the MJPEG view so HomeKit's ffmpeg can pull a stream
        self.hass.data[DOMAIN]["cameras"][self._entry.entry_id] = self
        ids = self._all_entity_ids
        if ids:
            self.async_on_remove(
                async_track_state_change_event(self.hass, ids, self._state_changed)
            )

    async def async_will_remove_from_hass(self) -> None:
        self.hass.data.get(DOMAIN, {}).get("cameras", {}).pop(self._entry.entry_id, None)

    async def stream_source(self) -> str:
        """Return a local, token-free MJPEG URL for HomeKit/ffmpeg to transcode.

        Points at 127.0.0.1 on HA's own HTTP port so the ffmpeg subprocess (same
        host) can always reach it without auth, DNS or TLS in the way. If you run
        Home Assistant with TLS bound directly on that port, override the stream
        source in the HomeKit `entity_config` instead.
        """
        port = self.hass.http.server_port
        return f"http://127.0.0.1:{port}/api/inverter_info/{self._entry.entry_id}/stream.mjpg"

    @callback
    def _state_changed(self, _event) -> None:
        self.async_write_ha_state()

    def _collect(self) -> tuple[dict, dict, float, bool]:
        """Read current states into the (values, extras, ts, stale) render inputs.

        Mirrors the standalone app's last-good behaviour: a flaky/unavailable
        sensor keeps its previous value and only that role is skipped, instead
        of blanking the whole diagram.
        """
        now = time.time()
        newest = 0.0            # most recent real sensor update among valid roles
        for role, eids in self._roles.items():
            total, ok = 0.0, False
            for eid in eids:
                st = self.hass.states.get(eid)
                if st is None:
                    continue
                try:
                    total += _to_watts(st.state, st.attributes.get("unit_of_measurement"))
                    ok = True
                    # track when HA last wrote this state, not when we rendered
                    newest = max(newest, st.last_updated.timestamp())
                except NoState:
                    continue
            if ok:
                self._last_good[role] = total
        if newest:
            self._last_ts = newest

        v = dict(self._last_good)
        if self._invert_batt and "batt" in v:
            v["batt"] = -v["batt"]
        if self._invert_grid and "grid" in v:
            v["grid"] = -v["grid"]

        ex = {}
        for key, eid in self._extras.items():
            st = self.hass.states.get(eid)
            ex[key] = st.state if st is not None else None

        stale = (now - self._last_ts) > self._stale_seconds if self._last_ts else True
        return v, ex, self._last_ts, stale

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        """Return a single rendered JPEG frame (used by snapshots & HomeKit)."""
        v, ex, ts, stale = self._collect()
        return await self.hass.async_add_executor_job(
            render.render, v, ex, ts, stale, self._labels, self._theme, self._lang, self._bg
        )

    async def handle_async_mjpeg_stream(self, request: web.Request) -> web.StreamResponse:
        """Stream continuously so the flow comets animate in the HA live view."""
        response = web.StreamResponse()
        response.content_type = "multipart/x-mixed-replace; boundary=frame"
        await response.prepare(request)
        period = 1.0 / self._fps
        try:
            while True:
                t0 = time.time()
                v, ex, ts, stale = self._collect()
                jpg = await self.hass.async_add_executor_job(
                    render.render, v, ex, ts, stale, self._labels, self._theme, self._lang, self._bg
                )
                await response.write(
                    b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n"
                    % len(jpg)
                    + jpg
                    + b"\r\n"
                )
                await asyncio.sleep(max(0.0, period - (time.time() - t0)))
        except (asyncio.CancelledError, ConnectionResetError, ConnectionError):
            pass
        return response
