"""Config flow for Vacuum Scheduler."""
from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_AWAY_DELAY_MINUTES,
    CONF_CLEAN_MODE_ENTITY,
    CONF_HOLD_ENTITIES,
    CONF_MOP_INTENSITY_ENTITY,
    CONF_NOTICE_IMAGE,
    CONF_NOTIFY_ENTITIES,
    CONF_PRESENCE_ENTITY,
    CONF_PROFILE_ENTITY,
    CONF_ROOMS_RAW,
    CONF_SEMESTER_INTERVAL_DAYS,
    CONF_STOP_WHEN_HOME,
    CONF_VACUUM_ENTITY,
    DEFAULT_AWAY_DELAY_MINUTES,
    DEFAULT_SEMESTER_INTERVAL_DAYS,
    DEFAULT_STOP_WHEN_HOME,
    DOMAIN,
    NOTICE_IMAGE_MAP,
    NOTICE_IMAGE_NONE,
)


class VacuumSchedulerConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._base_data: dict[str, Any] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}

        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")

        if user_input is not None:
            self._base_data = user_input
            return await self.async_step_rooms()

        schema = _base_schema()
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_rooms(self, user_input: dict[str, Any] | None = None):
        """Second step: paste segment-id/name pairs, one per line.

        Find each room's segment ID by running a manual segment clean from the
        Roborock app room-by-room and checking the logbook/history for the
        vacuum entity, or by inspecting the map data via the Roborock
        integration's diagnostics download.

        Actual schedule rows (which rooms, cycles, vacuum/mop mode) are built
        afterwards with drag-and-drop in the sidebar panel, not here.
        """
        errors: dict[str, str] = {}

        if user_input is not None:
            rooms = _parse_rooms(user_input.get(CONF_ROOMS_RAW, ""))
            if not rooms:
                errors["base"] = "no_rooms"
            else:
                data = {**self._base_data, "rooms": rooms}
                return self.async_create_entry(title="Vacuum Scheduler", data=data)

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_ROOMS_RAW,
                    description={"suggested_value": "16,Kök\n17,Vardagsrum\n18,Sovrum"},
                ): selector.TextSelector(selector.TextSelectorConfig(multiline=True)),
            }
        )
        return self.async_show_form(step_id="rooms", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry):
        return VacuumSchedulerOptionsFlow(config_entry)


class VacuumSchedulerOptionsFlow(config_entries.OptionsFlow):
    """Allow editing entities and room mapping from the integration's Configure button."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self._entry = config_entry
        self._base_data: dict[str, Any] = {}

    def _value(self, key: str):
        return (self._entry.options or self._entry.data).get(key)

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}

        if user_input is not None:
            self._base_data = user_input
            return await self.async_step_rooms()

        schema = _base_schema(
            suggested_vacuum=self._value(CONF_VACUUM_ENTITY),
            suggested_profile=self._value(CONF_PROFILE_ENTITY),
            suggested_presence=self._value(CONF_PRESENCE_ENTITY),
            suggested_away_delay=self._value(CONF_AWAY_DELAY_MINUTES),
            suggested_semester_interval=self._value(CONF_SEMESTER_INTERVAL_DAYS),
            suggested_mop_intensity=self._value(CONF_MOP_INTENSITY_ENTITY),
            suggested_hold=self._value(CONF_HOLD_ENTITIES),
            suggested_clean_mode=self._value(CONF_CLEAN_MODE_ENTITY),
            suggested_stop_when_home=self._value(CONF_STOP_WHEN_HOME),
            suggested_notify=self._value(CONF_NOTIFY_ENTITIES),
            suggested_notice_image=self._value(CONF_NOTICE_IMAGE),
        )
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)

    async def async_step_rooms(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}

        if user_input is not None:
            rooms = _parse_rooms(user_input.get(CONF_ROOMS_RAW, ""))
            if not rooms:
                errors["base"] = "no_rooms"
            else:
                return self.async_create_entry(
                    title="",
                    data={**self._base_data, "rooms": rooms},
                )

        suggested_rooms = "\n".join(
            f"{room.get('segment_id', '')},{room.get('name', '')}"
            for room in self._value("rooms") or []
        )
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_ROOMS_RAW,
                    description={
                        "suggested_value": suggested_rooms or "16,Kök\n17,Vardagsrum\n18,Sovrum"
                    },
                ): selector.TextSelector(selector.TextSelectorConfig(multiline=True)),
            }
        )
        return self.async_show_form(step_id="rooms", data_schema=schema, errors=errors)


def _base_schema(
    suggested_vacuum: str | None = None,
    suggested_profile: str | None = None,
    suggested_presence: str | None = None,
    suggested_away_delay: int | None = None,
    suggested_semester_interval: int | None = None,
    suggested_mop_intensity: str | None = None,
    suggested_hold: list[str] | None = None,
    suggested_clean_mode: str | None = None,
    suggested_stop_when_home: bool | None = None,
    suggested_notify: list[str] | None = None,
    suggested_notice_image: str | None = None,
) -> vol.Schema:
    vacuum_kwargs: dict[str, Any] = {}
    profile_kwargs: dict[str, Any] = {}
    presence_kwargs: dict[str, Any] = {}
    mop_kwargs: dict[str, Any] = {}
    hold_kwargs: dict[str, Any] = {}
    mode_kwargs: dict[str, Any] = {}
    notify_kwargs: dict[str, Any] = {}
    if suggested_vacuum:
        vacuum_kwargs["description"] = {"suggested_value": suggested_vacuum}
    if suggested_profile:
        profile_kwargs["description"] = {"suggested_value": suggested_profile}
    if suggested_presence:
        presence_kwargs["description"] = {"suggested_value": suggested_presence}
    if suggested_mop_intensity:
        mop_kwargs["description"] = {"suggested_value": suggested_mop_intensity}
    if suggested_hold:
        hold_kwargs["description"] = {"suggested_value": suggested_hold}
    if suggested_clean_mode:
        mode_kwargs["description"] = {"suggested_value": suggested_clean_mode}
    if suggested_notify:
        notify_kwargs["description"] = {"suggested_value": suggested_notify}

    schema: dict = {
        vol.Required(CONF_VACUUM_ENTITY, **vacuum_kwargs): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="vacuum")
        ),
        vol.Required(
            CONF_PRESENCE_ENTITY, **presence_kwargs
        ): selector.EntitySelector(
            selector.EntitySelectorConfig(
                domain=["zone", "person", "device_tracker", "group", "binary_sensor", "input_boolean"]
            )
        ),
        vol.Optional(
            CONF_AWAY_DELAY_MINUTES,
            default=suggested_away_delay if suggested_away_delay is not None else DEFAULT_AWAY_DELAY_MINUTES,
        ): selector.NumberSelector(
            selector.NumberSelectorConfig(min=0, max=120, step=1, mode=selector.NumberSelectorMode.BOX)
        ),
        vol.Optional(
            CONF_STOP_WHEN_HOME,
            default=DEFAULT_STOP_WHEN_HOME if suggested_stop_when_home is None else suggested_stop_when_home,
        ): selector.BooleanSelector(),
        vol.Optional(CONF_HOLD_ENTITIES, **hold_kwargs): selector.EntitySelector(
            selector.EntitySelectorConfig(domain=["input_boolean", "binary_sensor", "switch"], multiple=True)
        ),
        vol.Optional(CONF_NOTIFY_ENTITIES, **notify_kwargs): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="notify", multiple=True)
        ),
        # The map by default; anything typed in is taken as the picture's address.
        vol.Optional(CONF_NOTICE_IMAGE, default=suggested_notice_image or NOTICE_IMAGE_MAP): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[NOTICE_IMAGE_MAP, NOTICE_IMAGE_NONE],
                custom_value=True,
                mode=selector.SelectSelectorMode.DROPDOWN,
                translation_key=CONF_NOTICE_IMAGE,
            )
        ),
        vol.Optional(CONF_PROFILE_ENTITY, **profile_kwargs): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="input_boolean")
        ),
        vol.Optional(
            CONF_SEMESTER_INTERVAL_DAYS,
            default=suggested_semester_interval or DEFAULT_SEMESTER_INTERVAL_DAYS,
        ): selector.NumberSelector(
            selector.NumberSelectorConfig(min=1, max=30, step=1, mode=selector.NumberSelectorMode.BOX)
        ),
        vol.Optional(CONF_CLEAN_MODE_ENTITY, **mode_kwargs): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="select")
        ),
        vol.Optional(CONF_MOP_INTENSITY_ENTITY, **mop_kwargs): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="select")
        ),
    }
    return vol.Schema(schema)


def _parse_rooms(raw: str) -> list[dict]:
    rooms = []
    for line in raw.splitlines():
        line = line.strip()
        if not line or "," not in line:
            continue
        segment_id, name = line.split(",", 1)
        rooms.append({"segment_id": segment_id.strip(), "name": name.strip()})
    return rooms
