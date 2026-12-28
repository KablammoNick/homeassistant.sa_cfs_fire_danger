"""Event platform for SA CFS Fire Danger (forecast updates and new fire bans)."""
from __future__ import annotations

from datetime import datetime

from homeassistant.components.event import EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CoreState, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import CFSDataUpdateCoordinator, baseline_store, sa_today
from .entity import summary_device_info
from .updates import (
    FIRE_BAN_ISSUED,
    FIRE_BAN_LIFTED,
    RATINGS_UPDATED,
    event_type,
    find_updates,
    merge_baseline,
)

# Automations only start listening once Home Assistant has started, so an update
# published while it was down is held back briefly instead of being missed.
STARTUP_DELAY = 30


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the event platform."""
    async_add_entities(
        [CFSForecastUpdateEvent(entry.runtime_data.coordinator, entry.runtime_data.districts)]
    )


class CFSForecastUpdateEvent(CoordinatorEntity[CFSDataUpdateCoordinator], EventEntity):
    """Fires once each time the forecast changes for any selected district."""

    _attr_has_entity_name = True
    _attr_name = "Forecast update"
    _attr_icon = "mdi:bell-alert"
    _attr_unique_id = f"{DOMAIN}_forecast_update"
    _attr_event_types = [RATINGS_UPDATED, FIRE_BAN_ISSUED, FIRE_BAN_LIFTED]
    _unrecorded_attributes = frozenset({"districts"})

    def __init__(self, coordinator: CFSDataUpdateCoordinator, districts: list[str]) -> None:
        super().__init__(coordinator)
        self._districts = districts
        self._store = baseline_store(coordinator.hass)
        self._baseline: dict | None = None
        self._ready = False
        self._attr_device_info = summary_device_info()

    @property
    def available(self) -> bool:
        """Stay available when a fetch fails: the last event is still valid."""
        return True

    async def async_added_to_hass(self) -> None:
        self._baseline = await self._store.async_load()
        await super().async_added_to_hass()

        @callback
        def check(_now: datetime) -> None:
            self._ready = True
            self._handle_coordinator_update()

        @callback
        def started(hass: HomeAssistant) -> None:
            self.async_on_remove(async_call_later(hass, STARTUP_DELAY, check))

        self.async_on_remove(async_at_started(self.hass, started))

    @callback
    def _handle_coordinator_update(self) -> None:
        """Compare the latest feed with the last one reported."""
        if (
            not self._ready
            or self.hass.state is not CoreState.running
            or not self.coordinator.last_update_success
        ):
            return

        data = self.coordinator.data
        today = sa_today()
        old = self._baseline
        new = merge_baseline(old or {}, data["districts"], today)
        if new == old:
            return
        self._baseline = new
        self.coordinator.config_entry.async_create_task(self.hass, self._store.async_save(new))

        if old is None:
            return  # First run: nothing to compare with yet.

        updates = find_updates(old, new, data["districts"], self._districts, today)
        if not updates:
            return
        issued = data["issued"]
        self._trigger_event(
            event_type(updates),
            {"issued": issued.isoformat() if issued else None, "districts": updates},
        )
        self.async_write_ha_state()
