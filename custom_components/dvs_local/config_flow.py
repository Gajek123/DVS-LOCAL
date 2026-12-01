"""UI setup, reconfiguration and credential renewal."""
from __future__ import annotations

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers import selector

from .api import CameraApi, CameraAuthError, CameraError, UnsupportedCamera, normalize_host
from .const import DOMAIN, DEFAULT_PORT


class DvsConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def _form(self, step, user_input=None):
        entry = None
        if step == "reconfigure":
            entry = self._get_reconfigure_entry()
        elif step == "reauth_confirm":
            entry = self._get_reauth_entry()
        errors = {}
        if user_input is not None:
            data = {**dict(entry.data), **user_input} if entry else dict(user_input)
            try:
                data["host"] = normalize_host(data["host"])
                if step == "reauth_confirm":
                    data["host"] = entry.data["host"]
                    data["port"] = entry.data["port"]
                for existing in self._async_current_entries():
                    if (not entry or existing.entry_id != entry.entry_id) and (
                        existing.data["host"], existing.data["port"]
                    ) == (data["host"], data["port"]):
                        return self.async_abort(reason="already_configured")
                api = CameraApi(async_get_clientsession(self.hass), **data)
                await api.read()
            except ValueError:
                errors["host"] = "invalid_host"
            except CameraAuthError:
                errors["base"] = "invalid_auth"
            except UnsupportedCamera:
                errors["base"] = "unsupported_camera"
            except CameraError:
                errors["base"] = "cannot_connect"
            else:
                if entry:
                    return self.async_update_reload_and_abort(entry, data_updates=data)
                return self.async_create_entry(title=f"DVS {data['host']}", data=data)
        defaults = dict(entry.data) if entry else {}
        if user_input:
            defaults.update(user_input)
        fields = {
            vol.Required("host", default=defaults.get("host", "")): str,
            vol.Required("port", default=defaults.get("port", DEFAULT_PORT)): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
            vol.Required("username", default=defaults.get("username", "admin")): str,
            vol.Required("password"): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
        }
        if step == "reauth_confirm":
            fields = {key: value for key, value in fields.items() if key.schema in ("username", "password")}
        return self.async_show_form(step_id=step, data_schema=vol.Schema(fields), errors=errors)

    async def async_step_user(self, user_input=None):
        return await self._form("user", user_input)

    async def async_step_reconfigure(self, user_input=None):
        return await self._form("reconfigure", user_input)

    async def async_step_reauth(self, entry_data):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        return await self._form("reauth_confirm", user_input)
