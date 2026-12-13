"""Sensors for the Ruida laser integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfLength, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import RuidaConfigEntry
from .entity import RuidaEntity
from .monitor import FILE_TOTAL_UNKNOWN, OFFLINE, PHASES, RuidaState


def _ts(t: float | None) -> datetime | None:
    return datetime.fromtimestamp(t, tz=timezone.utc) if t else None


def _sec(ms: int | None) -> int | None:
    return round(ms / 1000) if ms is not None else None


@dataclass(frozen=True, kw_only=True)
class RuidaSensorDescription(SensorEntityDescription):
    value_fn: Callable[[RuidaState], Any]
    keep_when_offline: bool = False


SENSORS: tuple[RuidaSensorDescription, ...] = (
    RuidaSensorDescription(
        key="state",
        device_class=SensorDeviceClass.ENUM,
        options=PHASES,
        icon="mdi:laser-pointer",
        value_fn=lambda s: s.phase,
        keep_when_offline=True,
    ),
    RuidaSensorDescription(
        key="progress",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        icon="mdi:progress-clock",
        value_fn=lambda s: round(s.progress * 100, 1) if s.progress is not None else None,
    ),
    RuidaSensorDescription(
        key="elapsed",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        value_fn=lambda s: _sec(s.elapsed_ms) if s.active or s.phase in ("finished", "aborted") else 0,
    ),
    RuidaSensorDescription(
        key="remaining",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        value_fn=lambda s: _sec(s.remaining_ms),
    ),
    RuidaSensorDescription(
        key="estimated_finish",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda s: _ts(s.estimated_finish),
    ),
    RuidaSensorDescription(
        key="position_x",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.MILLIMETERS,
        suggested_display_precision=1,
        icon="mdi:axis-x-arrow",
        value_fn=lambda s: s.x_mm,
    ),
    RuidaSensorDescription(
        key="position_y",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.MILLIMETERS,
        suggested_display_precision=1,
        icon="mdi:axis-y-arrow",
        value_fn=lambda s: s.y_mm,
    ),
    RuidaSensorDescription(
        key="last_job_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        value_fn=lambda s: _sec(s.last_job_ms),
        keep_when_offline=True,
    ),
    RuidaSensorDescription(
        key="job_count",
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:counter",
        value_fn=lambda s: s.job_count,
        keep_when_offline=True,
    ),
    RuidaSensorDescription(
        key="laser_on_hours",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=1,
        value_fn=lambda s: round(s.laser_on_s / 3600, 2) if s.laser_on_s is not None else None,
        keep_when_offline=True,
    ),
    RuidaSensorDescription(
        key="total_steps",
        icon="mdi:stairs",
        value_fn=lambda s: s.job_length,
    ),
    RuidaSensorDescription(
        key="status_raw",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        icon="mdi:numeric",
        value_fn=lambda s: f"0x{s.status_raw:08X}" if s.status_raw is not None else None,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: RuidaConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(RuidaSensor(coordinator, d) for d in SENSORS)


class RuidaSensor(RuidaEntity, SensorEntity):
    entity_description: RuidaSensorDescription

    def __init__(self, coordinator, description: RuidaSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        s = self.coordinator.data
        if s is None:
            return None
        if s.phase == OFFLINE and not self.entity_description.keep_when_offline:
            return None
        return self.entity_description.value_fn(s)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        s = self.coordinator.data
        if s is None:
            return None
        if self.entity_description.key == "total_steps":
            fp = s.file_progress
            return {
                "current_step": s.file_done,  # controller address 06 21
                "file_progress": round(fp * 100, 1) if fp is not None else None,
                "no_file_loaded": s.job_length is not None and s.job_length >= FILE_TOTAL_UNKNOWN,
            }
        if self.entity_description.key != "progress":
            return None
        return {
            "source": "controller"
            if s.progress_from_controller
            else ("default_estimate" if s.expected_is_default else "learned_run_time"),
            "expected_seconds": _sec(s.expected_ms),
            "joined_mid_job": s.joined_mid_job,
            "job_fingerprint": s.job_length,
        }
