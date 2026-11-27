"""Unauthenticated local MJPEG endpoint, used as the camera's HomeKit stream source.

HomeKit camera accessories need a stream URL that HA's ffmpeg subprocess can open
and transcode to H.264. The in-process MJPEG that feeds the HA frontend lives
behind the authenticated camera proxy (token rotates), which ffmpeg can't use.
This view republishes the same frames at a stable, token-free path scoped by the
config entry's id (a UUID), reachable only from the HA host (ffmpeg runs there).
"""
from __future__ import annotations

from aiohttp import web
from homeassistant.components.http import HomeAssistantView


class InverterMjpegView(HomeAssistantView):
    """Serve the rendered power-flow MJPEG for a given config entry."""

    requires_auth = False
    url = "/api/inverter_info/{entry_id}/stream.mjpg"
    name = "api:inverter_info:stream"

    def __init__(self, cameras: dict) -> None:
        # live registry {entry_id: InverterFlowCamera}; the camera (un)registers itself
        self._cameras = cameras

    async def get(self, request: web.Request, entry_id: str) -> web.StreamResponse:
        camera = self._cameras.get(entry_id)
        if camera is None:
            return web.Response(status=404)
        return await camera.handle_async_mjpeg_stream(request)
