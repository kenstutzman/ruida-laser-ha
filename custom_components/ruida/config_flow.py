"""Config flow for the Ruida laser integration."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_NAME

from .const import (
    CONF_MAGIC,
    CONF_SCAN_INTERVAL,
    DEFAULT_MAGIC,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)
from .protocol import STATUS, RuidaClient, resolve


async def _resolve_or_none(host: str) -> str | None:
    try:
        return await resolve(host)
    except OSError:
        return None


async def _probe(host: str, magic: int) -> bool:
    client = RuidaClient(host, magic=magic, timeout=1.0)
    try:
        for _ in range(3):
            if await client.read_one(STATUS) is not None:
                return True
        return False
    except OSError:
        return False
    finally:
        client.close()


class RuidaConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            await self.async_set_unique_id(host)
            self._abort_if_unique_id_configured()
            try:
                magic = int(user_input[CONF_MAGIC], 16)
                if not 0 <= magic <= 0xFF:
                    raise ValueError
            except ValueError:
                errors[CONF_MAGIC] = "invalid_magic"
            else:
                # All entries share UDP source port 40200. Two entries for the same
                # controller (e.g. once by IP, once by host name) would steal each
                # other's replies, so compare resolved addresses, not host strings.
                ip = await _resolve_or_none(host)
                if ip is not None:
                    for entry in self._async_current_entries(include_ignore=False):
                        if await _resolve_or_none(entry.data[CONF_HOST]) == ip:
                            return self.async_abort(reason="already_configured")
                if await _probe(host, magic):
                    return self.async_create_entry(
                        title=user_input[CONF_NAME], data={**user_input, CONF_HOST: host}
                    )
                errors["base"] = "cannot_connect"

        schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default="10.0.0.202"): str,
                vol.Required(CONF_NAME, default="Laser"): str,
                vol.Required(CONF_MAGIC, default=DEFAULT_MAGIC): str,
                vol.Required(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=60)
                ),
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input or {}),
            errors=errors,
        )
