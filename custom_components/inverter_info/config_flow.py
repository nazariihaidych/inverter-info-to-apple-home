"""Config & options flow for Inverter Info to Apple Home."""
from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_BG_COLOR,
    CONF_INVERT_BATT,
    CONF_INVERT_GRID,
    CONF_LANG,
    CONF_NAME,
    CONF_STALE_SECONDS,
    CONF_STREAM_FPS,
    CONF_THEME,
    DEFAULT_LANG,
    DEFAULT_NAME,
    DEFAULT_STALE_SECONDS,
    DEFAULT_STREAM_FPS,
    DEFAULT_THEME,
    DOMAIN,
    EXTRA_KEYS,
    LABEL_FIELDS,
    LANGS,
    ROLE_KEYS,
    THEMES,
)

# default background as an [r, g, b] triple for the native colour picker
_DEFAULT_BG_RGB = [0, 0, 0]


def _bg_default(d: dict[str, Any]) -> list[int]:
    """Current bg value coerced to the [r, g, b] list the colour selector wants."""
    cur = d.get(CONF_BG_COLOR)
    if isinstance(cur, (list, tuple)) and len(cur) == 3:
        return [int(c) for c in cur]
    if isinstance(cur, str) and cur.startswith("#") and len(cur) == 7:
        return [int(cur[1:3], 16), int(cur[3:5], 16), int(cur[5:7], 16)]
    return list(_DEFAULT_BG_RGB)


def _entity(multiple: bool = True) -> selector.EntitySelector:
    return selector.EntitySelector(selector.EntitySelectorConfig(multiple=multiple))


def _select(options, translation_key: str) -> selector.SelectSelector:
    """Localisable dropdown (option labels come from the `selector` translations)."""
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=list(options),
            translation_key=translation_key,
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


def _roles_schema(d: dict[str, Any]) -> vol.Schema:
    fields: dict[Any, Any] = {
        vol.Optional(CONF_NAME, default=d.get(CONF_NAME, DEFAULT_NAME)): str,
        vol.Optional(CONF_THEME, default=d.get(CONF_THEME, DEFAULT_THEME)): _select(THEMES, "theme"),
        vol.Optional(CONF_LANG, default=d.get(CONF_LANG, DEFAULT_LANG)): _select(LANGS, "language"),
        vol.Optional(CONF_BG_COLOR, default=_bg_default(d)): selector.ColorRGBSelector(),
    }
    for role in ROLE_KEYS:
        fields[vol.Optional(role, default=d.get(role, []))] = _entity(multiple=True)
    fields[vol.Optional(CONF_INVERT_BATT, default=d.get(CONF_INVERT_BATT, False))] = bool
    fields[vol.Optional(CONF_INVERT_GRID, default=d.get(CONF_INVERT_GRID, False))] = bool
    fields[vol.Optional(
        CONF_STALE_SECONDS, default=d.get(CONF_STALE_SECONDS, DEFAULT_STALE_SECONDS)
    )] = vol.Coerce(float)
    fields[vol.Optional(
        CONF_STREAM_FPS, default=d.get(CONF_STREAM_FPS, DEFAULT_STREAM_FPS)
    )] = vol.Coerce(float)
    return vol.Schema(fields)


def _labels_schema(d: dict[str, Any]) -> vol.Schema:
    fields: dict[Any, Any] = {}
    for ckey, (_rkey, default) in LABEL_FIELDS.items():
        fields[vol.Optional(ckey, default=d.get(ckey, default))] = str
    return vol.Schema(fields)


def _extras_schema(d: dict[str, Any]) -> vol.Schema:
    fields: dict[Any, Any] = {}
    for key in EXTRA_KEYS:
        cur = d.get(key)
        marker = vol.Optional(key, default=cur) if cur else vol.Optional(key)
        fields[marker] = _entity(multiple=False)
    return vol.Schema(fields)


def _clean(data: dict[str, Any]) -> dict[str, Any]:
    """Drop empty entity selections so absent roles/extras stay unset."""
    out: dict[str, Any] = {}
    for k, v in data.items():
        if v in (None, "", []):
            continue
        out[k] = v
    return out


class InverterInfoConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle the initial setup."""

    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            # keep booleans/numbers even when falsy; only strip empty entity lists
            self._data.update(user_input)
            return await self.async_step_labels()
        return self.async_show_form(step_id="user", data_schema=_roles_schema({}))

    async def async_step_labels(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            self._data.update(user_input)   # keep as-is (empty = blank that label)
            return await self.async_step_extras()
        return self.async_show_form(step_id="labels", data_schema=_labels_schema({}))

    async def async_step_extras(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            self._data.update(_clean(user_input))
            title = self._data.get(CONF_NAME, DEFAULT_NAME)
            return self.async_create_entry(title=title, data=self._data)
        return self.async_show_form(step_id="extras", data_schema=_extras_schema({}))

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> "InverterInfoOptionsFlow":
        return InverterInfoOptionsFlow(config_entry)


class InverterInfoOptionsFlow(config_entries.OptionsFlow):
    """Edit roles, extras and behaviour after setup."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self._entry = config_entry
        self._data: dict[str, Any] = {}

    def _current(self) -> dict[str, Any]:
        return {**self._entry.data, **self._entry.options}

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            self._data.update(user_input)
            return await self.async_step_labels()
        return self.async_show_form(step_id="init", data_schema=_roles_schema(self._current()))

    async def async_step_labels(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            self._data.update(user_input)
            return await self.async_step_extras()
        return self.async_show_form(step_id="labels", data_schema=_labels_schema(self._current()))

    async def async_step_extras(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            merged = {**self._data, **_clean(user_input)}
            return self.async_create_entry(title="", data=merged)
        return self.async_show_form(step_id="extras", data_schema=_extras_schema(self._current()))
