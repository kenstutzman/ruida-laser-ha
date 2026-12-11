"""Binary sensors for the Ruida laser integration."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import RuidaConfigEntry
from .entity import RuidaEntity
from .monitor import OFFLINE


async def async_setup_entry(
    hass: HomeAssistant, entry: RuidaConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    c = entry.runtime_data
    async_add_entities([RuidaRunning(c), RuidaOnline(c)])


class RuidaRunning(RuidaEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.RUNNING
    _attr_icon = "mdi:laser-pointer"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "running")

    @property
    def is_on(self) -> bool | None:
        s = self.coordinator.data
        return s.active if s else None


class RuidaOnline(RuidaEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "online")

    @property
    def is_on(self) -> bool | None:
        s = self.coordinator.data
        return s is not None and s.phase != OFFLINE
