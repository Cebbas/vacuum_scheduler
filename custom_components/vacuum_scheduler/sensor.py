"""Sensors exposing the current room list and schedules to the Lovelace card."""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, EVENT_SCHEDULE_UPDATED


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback):
    store = hass.data[DOMAIN][entry.entry_id]["store"]
    entities = [
        VacuumSchedulerRoomsSensor(store, entry),
        VacuumSchedulerScheduleSensor(store, entry, "normal"),
        VacuumSchedulerScheduleSensor(store, entry, "semester"),
    ]
    async_add_entities(entities)

    @callback
    def _handle_update(event):
        for e in entities:
            e.async_write_ha_state()

    # Must be torn down on unload/reload, otherwise every reload stacks another
    # listener that keeps firing against this setup's now-removed entities.
    entry.async_on_unload(hass.bus.async_listen(EVENT_SCHEDULE_UPDATED, _handle_update))


class VacuumSchedulerRoomsSensor(SensorEntity):
    _attr_icon = "mdi:floor-plan"
    _attr_name = "Vacuum Scheduler Rooms"

    def __init__(self, store, entry: ConfigEntry) -> None:
        self._store = store
        self._attr_unique_id = f"{entry.entry_id}_rooms"

    @property
    def native_value(self):
        return len(self._store.data.get("rooms", []))

    @property
    def extra_state_attributes(self):
        return {"rooms": self._store.data.get("rooms", [])}


class VacuumSchedulerScheduleSensor(SensorEntity):
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, store, entry: ConfigEntry, profile: str) -> None:
        self._store = store
        self._profile = profile
        self._attr_name = f"Vacuum Scheduler {profile.capitalize()} Schedule"
        self._attr_unique_id = f"{entry.entry_id}_schedule_{profile}"

    @property
    def native_value(self):
        return len(self._store.data.get("schedules", {}).get(self._profile, []))

    @property
    def extra_state_attributes(self):
        return {
            "profile": self._profile,
            "blocks": self._store.data.get("schedules", {}).get(self._profile, []),
        }
