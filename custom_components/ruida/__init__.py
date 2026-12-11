"""Ruida laser controller integration (read-only UDP monitoring)."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import RuidaCoordinator

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR]

type RuidaConfigEntry = ConfigEntry[RuidaCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: RuidaConfigEntry) -> bool:
    coordinator = RuidaCoordinator(hass, entry)
    await coordinator.async_load()
    # The laser is often switched off; that's an "offline" state, not a setup error.
    await coordinator.async_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: RuidaConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        await entry.runtime_data.async_shutdown()
    return ok
