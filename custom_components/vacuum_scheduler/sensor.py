"""Sensors exposing the current room list and schedules to the Lovelace card."""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event

from . import (
    _active_profile,
    _device_sensor,
    _entry_value,
    _held_by,
    _house_is_empty,
    clean_options,
    map_image_entity,
    remaining_jobs,
)
from .const import (
    CONF_PRESENCE_ENTITY,
    CONF_VACUUM_ENTITY,
    DOMAIN,
    EVENT_SCHEDULE_UPDATED,
)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback):
    store = hass.data[DOMAIN][entry.entry_id]["store"]
    entities = [
        VacuumSchedulerRoomsSensor(store, entry),
        VacuumSchedulerScheduleSensor(store, entry, "normal"),
        VacuumSchedulerScheduleSensor(store, entry, "semester"),
        VacuumSchedulerStatusSensor(hass.data[DOMAIN][entry.entry_id], entry),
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
        return {
            "rooms": self._store.data.get("rooms", []),
            "zones": self._store.data.get("zones", []),
            "paused": {room: pause["since"] for room, pause in self._store.data["paused"].items()},
            "settings": dict(self._store.data["settings"]),
        }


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


class VacuumSchedulerStatusSensor(SensorEntity):
    """What the scheduler is doing right now, for the panel."""

    _attr_icon = "mdi:robot-vacuum"
    _attr_name = "Vacuum Scheduler Status"
    _attr_should_poll = False

    def __init__(self, data: dict, entry: ConfigEntry) -> None:
        self._data = data
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_status"

    async def async_added_to_hass(self) -> None:
        # The robot's map and sensors may load after us: look again when it changes.
        # And whether the house is empty, for the panel.
        watched = [
            e for e in (_entry_value(self._entry, CONF_VACUUM_ENTITY), _entry_value(self._entry, CONF_PRESENCE_ENTITY)) if e
        ]
        if watched:

            @callback
            def _refresh(_event) -> None:
                self.async_write_ha_state()

            self.async_on_remove(async_track_state_change_event(self.hass, watched, _refresh))

    @property
    def native_value(self) -> str:
        if self._data["current_block"]:
            return "running"
        if _held_by(self.hass, self._entry):
            return "held"
        return "countdown" if self._data["next_run"] else "waiting"

    @property
    def extra_state_attributes(self):
        next_run = self._data["next_run"]
        countdown_from = self._data.get("countdown_from")
        vacuum = _entry_value(self._entry, CONF_VACUUM_ENTITY)
        return {
            "vacuum_entity": vacuum,
            # The robot's own sensors and map, for the panel to show live.
            "battery_entity": _device_sensor(self.hass, vacuum, device_class="battery") if vacuum else None,
            "robot_status_entity": _device_sensor(self.hass, vacuum, translation_key="status") if vacuum else None,
            "map_entity": map_image_entity(self.hass, vacuum),
            "clean_options": clean_options(self.hass, self._entry),
            "active_profile": _active_profile(self.hass, self._entry),
            "house_empty": _house_is_empty(self.hass, self._entry),
            "held_by": _held_by(self.hass, self._entry),
            "current_block": self._data["current_block"],
            "current_job": self._data.get("current_job"),
            "next_run": next_run.isoformat() if next_run else None,
            "countdown_from": countdown_from.isoformat() if next_run and countdown_from else None,
            "charging_to": self._data.get("charging_to"),
            "remaining": remaining_jobs(self._data["store"]),
            "last_run": dict(self._data["store"].data["run_state"]["last_run"]),
        }
