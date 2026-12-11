"""Base entity for the Ruida integration."""

from __future__ import annotations

from homeassistant.const import CONF_NAME
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import RuidaCoordinator


class RuidaEntity(CoordinatorEntity[RuidaCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: RuidaCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.data.get(CONF_NAME) or "Laser",
            manufacturer="Ruida",
            model="RDC644x controller",
            configuration_url=None,
        )
