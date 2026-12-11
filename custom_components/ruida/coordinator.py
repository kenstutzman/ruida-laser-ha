"""Polling coordinator for the Ruida laser integration."""

from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import (
    CONF_MAGIC,
    CONF_SCAN_INTERVAL,
    DEFAULT_MAGIC,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    EVENT_JOB_ABORTED,
    EVENT_JOB_FINISHED,
    EVENT_JOB_STARTED,
    STORAGE_VERSION,
)
from .monitor import ABORTED, FINISHED, PAUSED, RUNNING, RuidaMonitor, RuidaState
from .protocol import RuidaClient

_LOGGER = logging.getLogger(__name__)


class RuidaCoordinator(DataUpdateCoordinator[RuidaState]):
    """Polls the controller and keeps learned job times in .storage."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        interval = entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.data[CONF_HOST]}",
            update_interval=timedelta(seconds=interval),
            always_update=False,
        )
        self.entry = entry
        self.host: str = entry.data[CONF_HOST]
        magic = int(entry.data.get(CONF_MAGIC, DEFAULT_MAGIC), 16)
        self.client = RuidaClient(self.host, magic=magic)
        self._store: Store[dict[str, int]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.job_times.{entry.entry_id}"
        )
        self.job_times: dict[str, int] = {}
        self.monitor: RuidaMonitor | None = None

    async def async_load(self) -> None:
        self.job_times = await self._store.async_load() or {}
        self.monitor = RuidaMonitor(self.client, self.job_times, self._save_job_times)

    def _save_job_times(self) -> None:
        self._store.async_delay_save(lambda: dict(self.job_times), 1)

    async def _async_update_data(self) -> RuidaState:
        assert self.monitor is not None
        prev = self.monitor.state.phase
        state = await self.monitor.poll()
        self._fire_events(prev, state)
        return state

    def _fire_events(self, prev: str, state: RuidaState) -> None:
        if prev == state.phase:
            return
        base = {"host": self.host, "entry_id": self.entry.entry_id}
        if state.phase == RUNNING and prev not in (RUNNING, PAUSED):
            self.hass.bus.async_fire(
                EVENT_JOB_STARTED,
                {**base, "expected_seconds": (state.expected_ms or 0) / 1000},
            )
        elif state.phase == FINISHED:
            self.hass.bus.async_fire(
                EVENT_JOB_FINISHED,
                {**base, "run_seconds": (state.last_job_ms or 0) / 1000,
                 "job_count": state.job_count},
            )
        elif state.phase == ABORTED:
            self.hass.bus.async_fire(
                EVENT_JOB_ABORTED, {**base, "run_seconds": state.elapsed_ms / 1000}
            )

    async def async_shutdown(self) -> None:
        await super().async_shutdown()
        self.client.close()
