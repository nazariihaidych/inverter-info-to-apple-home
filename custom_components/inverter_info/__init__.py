"""Inverter Info to Apple Home — render inverter power flow as a HA camera."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN, PLATFORMS
from .view import InverterMjpegView


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up a config entry: register the MJPEG view and the camera platform."""
    store = hass.data.setdefault(DOMAIN, {})
    store.setdefault("cameras", {})          # entry_id -> InverterFlowCamera (for the view)
    if not store.get("view_registered"):
        hass.http.register_view(InverterMjpegView(store["cameras"]))
        store["view_registered"] = True

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the entry when its options change."""
    await hass.config_entries.async_reload(entry.entry_id)
