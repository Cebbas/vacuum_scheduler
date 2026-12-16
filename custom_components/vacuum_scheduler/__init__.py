"""Vacuum Scheduler - drag-built, presence-triggered room cleaning for a Roborock vacuum."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.frontend import add_extra_js_url, async_remove_panel
from homeassistant.components.panel_custom import async_register_panel
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (
    CoreState,
    Event,
    HomeAssistant,
    ServiceCall,
    State,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from .const import (
    CARD_ELEMENT_NAME,
    CARD_FILENAME,
    CHARGE_TIMEOUT_SECONDS,
    CHARGED_ENOUGH,
    CHARGING_STATES,
    CLEAN_MODE_OPTIONS,
    CONF_AWAY_DELAY_MINUTES,
    CONF_CLEAN_MODE_ENTITY,
    CONF_HOLD_ENTITIES,
    CONF_MOP_INTENSITY_ENTITY,
    CONF_NOTICE_IMAGE,
    CONF_NOTIFY_ENTITIES,
    CONF_PRESENCE_ENTITY,
    CONF_PROFILE_ENTITY,
    CONF_SEMESTER_INTERVAL_DAYS,
    CONF_STOP_WHEN_HOME,
    CONF_VACUUM_ENTITY,
    CYCLE_COMPLETE_TIMEOUT_SECONDS,
    CYCLE_SETTLE_SECONDS,
    CYCLE_START_GRACE_SECONDS,
    DAILY_CHECK_HOUR,
    DEFAULT_AWAY_DELAY_MINUTES,
    DEFAULT_CLEAN_MODE,
    DEFAULT_CYCLES,
    DEFAULT_RESTART_AFTER_DAYS,
    DEFAULT_SEMESTER_INTERVAL_DAYS,
    DEFAULT_SETTINGS,
    DEFAULT_STOP_WHEN_HOME,
    DOCK_ATTEMPTS,
    DOCK_RETRY_SECONDS,
    DOMAIN,
    EVENT_SCHEDULE_UPDATED,
    MAX_CYCLES,
    MIN_CYCLES,
    NOTICE_IMAGE_MAP,
    NOTICE_IMAGE_NONE,
    PANEL_ICON,
    PANEL_TITLE,
    PANEL_URL_PATH,
    PAUSED_GIVE_UP_SECONDS,
    PAUSED_ROOM_REMINDER_DAYS,
    QUICK_SETTLE_SECONDS,
    RETRY_SECONDS,
    STATIC_URL_BASE,
    STORAGE_KEY,
    STORAGE_VERSION,
)
from .maps import get_current_map, get_current_map_name, get_maps

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["sensor"]

SET_BLOCKS_SCHEMA = vol.Schema({vol.Required("profile"): cv.string, vol.Required("blocks"): list})
SET_ROOMS_SCHEMA = vol.Schema({vol.Required("rooms"): list})
_PERCENT = vol.All(vol.Coerce(int), vol.Range(min=0, max=100))
SET_SETTINGS_SCHEMA = vol.Schema(
    {
        vol.Optional("start_now_above"): _PERCENT,
        vol.Optional("charge_below"): _PERCENT,
        vol.Optional("charge_until"): _PERCENT,
    }
)
SET_ROOM_PAUSED_SCHEMA = vol.Schema({vol.Required("room"): cv.string, vol.Required("paused"): cv.boolean})
SET_ZONES_SCHEMA = vol.Schema(
    {
        vol.Required("zones"): [
            vol.Schema(
                {
                    vol.Required("id"): cv.string,
                    vol.Required("name"): vol.All(cv.string, vol.Strip, vol.Length(min=1)),
                    # Two opposite corners in the robot's map coordinates (mm).
                    vol.Required("coords"): vol.All([vol.Coerce(int)], vol.Length(min=4, max=4)),
                    # Which map (floor) the coordinates belong to.
                    vol.Optional("map"): vol.Any(None, vol.Coerce(int)),
                    vol.Optional("map_name"): vol.Any(None, cv.string),
                }
            )
        ]
    }
)


def _empty_data() -> dict:
    return {
        "rooms": [],
        "zones": [],
        # Rooms left out of all passes: segment id -> {"since": date, "notified": bool}
        "paused": {},
        "schedules": {"normal": [], "semester": []},
        "settings": dict(DEFAULT_SETTINGS),
        "run_state": {
            "date": None,
            "cleaned_rooms": [],
            "cleaned_modes": {},
            # Rooms and zones done since everyone last left, for "first, every time".
            "away_cleaned": [],
            # The day the "all done for today" notice was sent, so it's sent once.
            "done_notified": None,
            "last_run": {},
            "progress": {},
            "last_clean": None,
        },
    }


class VacuumSchedulerStore:
    """Wraps HA's Store helper so the rest of the integration doesn't touch disk directly."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.data: dict = _empty_data()

    async def async_load(self) -> None:
        stored = await self._store.async_load()
        if stored:
            # Merge so upgrades that add new keys (e.g. run_state) don't crash on old data.
            self.data = {**_empty_data(), **stored}
            self.data["run_state"] = {**_empty_data()["run_state"], **self.data["run_state"]}
            self.data["settings"] = {**DEFAULT_SETTINGS, **self.data["settings"]}

    async def async_save(self) -> None:
        await self._store.async_save(self.data)

    def ensure_today(self) -> bool:
        """Reset the daily room dedupe if the date has rolled over. Returns True if changed."""
        today = dt_util.now().date().isoformat()
        run_state = self.data["run_state"]
        if run_state.get("date") != today:
            run_state["date"] = today
            run_state["cleaned_rooms"] = []
            run_state["cleaned_modes"] = {}
            return True
        return False


async def _async_register_frontend(hass: HomeAssistant) -> None:
    """Serve the card JS from the integration and pin it to the sidebar.

    Runs once per HA process (guarded below) since re-registering the same
    panel path on entry reload raises.
    """
    www_dir = Path(__file__).parent / "www"
    try:
        from homeassistant.components.http import StaticPathConfig

        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL_BASE, str(www_dir), True)]
        )
    except ImportError:
        # Older HA cores (pre-2024.7) only have the sync/deprecated helper.
        hass.http.register_static_path(STATIC_URL_BASE, str(www_dir), cache_headers=True)

    # The file is served with long-lived cache headers, so the URL has to change
    # with each release or browsers keep running the old card after an update.
    integration = await async_get_integration(hass, DOMAIN)
    module_url = f"{STATIC_URL_BASE}/{CARD_FILENAME}?v={integration.version}"

    await async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name=CARD_ELEMENT_NAME,
        sidebar_title=PANEL_TITLE,
        sidebar_icon=PANEL_ICON,
        module_url=module_url,
        require_admin=False,
    )

    # Also load the module on every frontend page (not just the panel route),
    # so `type: custom:vacuum-scheduler-card` works in a normal dashboard too
    # without a manual Lovelace resource.
    add_extra_js_url(hass, module_url)


@websocket_api.websocket_command({vol.Required("type"): "vacuum_scheduler/maps"})
@callback
def _ws_get_maps(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    entry = next(iter(hass.config_entries.async_loaded_entries(DOMAIN)), None)
    maps = get_maps(hass, _entry_value(entry, CONF_VACUUM_ENTITY)) if entry else []
    connection.send_result(msg["id"], {"maps": maps})


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    hass.data.setdefault(DOMAIN, {})

    if "panel_registered" not in hass.data[DOMAIN]:
        await _async_register_frontend(hass)
        websocket_api.async_register_command(hass, _ws_get_maps)
        hass.data[DOMAIN]["panel_registered"] = True

    store = VacuumSchedulerStore(hass)
    await store.async_load()
    needs_save = False

    configured_rooms = _entry_value(entry, "rooms") or []
    if configured_rooms and store.data.get("rooms") != configured_rooms:
        store.data["rooms"] = configured_rooms
        needs_save = True

    if store.ensure_today():
        needs_save = True

    if needs_save:
        await store.async_save()

    hass.data[DOMAIN][entry.entry_id] = {
        "store": store,
        "entry": entry,
        "away_timer_unsub": None,
        "run_lock": asyncio.Lock(),
        "next_run": None,
        "countdown_from": None,
        "charging_to": None,
        "current_block": None,
        "current_job": None,
        "run_task": None,
    }

    async def handle_set_blocks(call: ServiceCall) -> None:
        store.data.setdefault("schedules", {})[call.data["profile"]] = call.data["blocks"]
        await store.async_save()
        hass.bus.async_fire(EVENT_SCHEDULE_UPDATED, {"profile": call.data["profile"]})

    async def handle_set_rooms(call: ServiceCall) -> None:
        store.data["rooms"] = call.data["rooms"]
        await store.async_save()
        hass.bus.async_fire(EVENT_SCHEDULE_UPDATED, {"profile": None})

    async def handle_set_zones(call: ServiceCall) -> None:
        zones = []
        for zone in call.data["zones"]:
            x1, y1, x2, y2 = zone["coords"]
            if x1 == x2 or y1 == y2:
                raise ServiceValidationError(f"Zone {zone['name']} has no area")
            zones.append({**zone, "coords": [min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)]})
        store.data["zones"] = zones
        await store.async_save()
        _notify(hass)

    async def handle_set_room_paused(call: ServiceCall) -> None:
        room = call.data["room"]
        if room not in {r["segment_id"] for r in store.data["rooms"]}:
            raise ServiceValidationError(f"No room with segment ID {room}")
        if call.data["paused"]:
            store.data["paused"].setdefault(room, {"since": dt_util.now().date().isoformat(), "notified": False})
        elif store.data["paused"].pop(room, None):
            await hass.services.async_call(
                "persistent_notification", "dismiss", {"notification_id": f"vacuum_scheduler_room_{room}"}
            )
        await store.async_save()
        _notify(hass)

    async def handle_set_settings(call: ServiceCall) -> None:
        settings = {**store.data["settings"], **call.data}
        if settings["charge_below"] and settings["charge_until"] <= settings["charge_below"]:
            raise ServiceValidationError("Charge to a higher level than the one it waits at")
        store.data["settings"] = settings
        await store.async_save()
        _notify(hass)

    async def handle_run_block_now(call: ServiceCall) -> None:
        block = next(
            (b for b in store.data["schedules"].get(call.data["profile"], []) if b["id"] == call.data["block_id"]),
            None,
        )
        if block is None:
            raise ServiceValidationError(f"No block {call.data['block_id']} in profile {call.data['profile']}")
        if not _block_jobs(store, block):
            raise ServiceValidationError("Everything in this pass is turned off or removed")
        lock = hass.data[DOMAIN][entry.entry_id]["run_lock"]
        if lock.locked():
            raise ServiceValidationError("A cleaning pass is already running")

        async def _run() -> None:
            async with lock:
                await _run_block(hass, entry, store, block, manual=True)

        # A pass takes as long as the robot does; don't hold the service call open.
        entry.async_create_background_task(hass, _run(), "vacuum_scheduler manual pass")

    # Single-instance integration: register services once per setup lifecycle.
    if not hass.services.has_service(DOMAIN, "set_blocks"):
        hass.services.async_register(DOMAIN, "set_blocks", handle_set_blocks, schema=SET_BLOCKS_SCHEMA)
    if not hass.services.has_service(DOMAIN, "set_rooms"):
        hass.services.async_register(DOMAIN, "set_rooms", handle_set_rooms, schema=SET_ROOMS_SCHEMA)
    if not hass.services.has_service(DOMAIN, "set_zones"):
        hass.services.async_register(DOMAIN, "set_zones", handle_set_zones, schema=SET_ZONES_SCHEMA)
    if not hass.services.has_service(DOMAIN, "set_room_paused"):
        hass.services.async_register(
            DOMAIN, "set_room_paused", handle_set_room_paused, schema=SET_ROOM_PAUSED_SCHEMA
        )
    if not hass.services.has_service(DOMAIN, "set_settings"):
        hass.services.async_register(DOMAIN, "set_settings", handle_set_settings, schema=SET_SETTINGS_SCHEMA)
    if not hass.services.has_service(DOMAIN, "run_block_now"):
        hass.services.async_register(
            DOMAIN,
            "run_block_now",
            handle_run_block_now,
            schema=vol.Schema({vol.Required("profile"): cv.string, vol.Required("block_id"): cv.string}),
        )

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    # Presence engine: a pass runs once everyone's been away for
    # away_delay_minutes, instead of at a fixed clock time.
    presence_entity = _entry_value(entry, CONF_PRESENCE_ENTITY)
    unsub_presence = None
    if presence_entity:
        @callback
        def _on_presence_change(event: Event) -> None:
            new_state = event.data.get("new_state")
            # While HA starts, a zone counts nobody until the people are loaded.
            if new_state is None or hass.state is not CoreState.running:
                return
            was_away = _state_is_away(event.data.get("old_state"))
            if not _state_is_away(new_state):
                _cancel_away_timer(hass, entry)
                # A tracker dropping out is no reason to abort a pass.
                if new_state.state not in ("unknown", "unavailable"):
                    _stop_run(hass, entry)
                    _start_new_away(hass, store)
            elif not was_away:
                # Only on the home -> away transition: attribute updates (GPS) and
                # moves between zones while away must not restart the countdown.
                _start_away_timer(hass, entry, store)

        unsub_presence = async_track_state_change_event(hass, [presence_entity], _on_presence_change)

        # Already away when HA (re)starts - pick up the countdown where it
        # would have been, instead of waiting a full fresh delay. Only once HA
        # has started: before that a zone can say nobody is home when they are.
        @callback
        def _on_started(_hass: HomeAssistant) -> None:
            _start_away_timer(hass, entry, store)

        entry.async_on_unload(async_at_started(hass, _on_started))

        # Presence never changes during a trip, so vacation passes also need a
        # daily nudge to run more than once.
        @callback
        def _daily_check(_now: datetime) -> None:
            if _active_profile(hass, entry) != "semester" or not _house_is_empty(hass, entry):
                return
            if hass.data[DOMAIN][entry.entry_id]["away_timer_unsub"] is None:
                _start_profile_run(hass, entry, store)

        entry.async_on_unload(
            async_track_time_change(hass, _daily_check, hour=DAILY_CHECK_HOUR, minute=0, second=0)
        )
    else:
        _LOGGER.warning(
            "Vacuum Scheduler: no presence entity configured, schedules will never trigger"
        )

    if hold_entities := _entry_value(entry, CONF_HOLD_ENTITIES):
        @callback
        def _on_hold_change(event: Event) -> None:
            old_state, new_state = event.data.get("old_state"), event.data.get("new_state")
            if old_state and new_state and old_state.state == new_state.state:
                return
            if _held_by(hass, entry):
                _cancel_away_timer(hass, entry)
                if new_state and new_state.state == "on":
                    _stop_run(hass, entry)
            elif presence_entity and _house_is_empty(hass, entry):
                # They're leaving now, so count the full delay from here.
                _schedule_profile_run(hass, entry, store, _away_delay_seconds(entry))
            _notify(hass)

        entry.async_on_unload(async_track_state_change_event(hass, hold_entities, _on_hold_change))

    # The panel shows which profile is active.
    if profile_entity := _entry_value(entry, CONF_PROFILE_ENTITY):
        entry.async_on_unload(
            async_track_state_change_event(hass, [profile_entity], callback(lambda _event: _notify(hass)))
        )

    async def _room_reminder(_now: datetime) -> None:
        await _remind_paused_rooms(hass, entry, store)

    entry.async_on_unload(
        async_track_time_change(hass, _room_reminder, hour=DAILY_CHECK_HOUR, minute=0, second=0)
    )

    # Error notifications: tell the person if the vacuum errors out mid-schedule.
    vacuum_entity = _entry_value(entry, CONF_VACUUM_ENTITY)
    unsub_error = None
    if vacuum_entity:
        async def _on_vacuum_state(event: Event) -> None:
            new_state = event.data.get("new_state")
            if new_state is None:
                return
            today = dt_util.now().date().isoformat()
            # Any cleaning counts, also one started from the Roborock app.
            if new_state.state == "cleaning" and store.data["run_state"]["last_clean"] != today:
                store.data["run_state"]["last_clean"] = today
                await store.async_save()
            if new_state.state == "error":
                old_state = event.data.get("old_state")
                if old_state and old_state.state == "error":
                    return
                error_desc = new_state.attributes.get("error") or "okänt fel"
                await _send_notice(
                    hass,
                    entry,
                    f"vacuum_scheduler_error_{entry.entry_id}",
                    "Dammsugarschema avbrutet",
                    f"{vacuum_entity} rapporterade ett fel under städning: {error_desc}",
                )

        unsub_error = async_track_state_change_event(hass, [vacuum_entity], _on_vacuum_state)

    hass.data[DOMAIN][entry.entry_id]["unsub_presence"] = unsub_presence
    hass.data[DOMAIN][entry.entry_id]["unsub_error"] = unsub_error

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    data = hass.data[DOMAIN].pop(entry.entry_id, None)
    if data:
        if data.get("unsub_presence"):
            data["unsub_presence"]()
        if data.get("unsub_error"):
            data["unsub_error"]()
        if data.get("away_timer_unsub"):
            data["away_timer_unsub"]()

    # "panel_registered" is the only other key left once entries are gone.
    if not any(k != "panel_registered" for k in hass.data[DOMAIN]):
        if hass.services.has_service(DOMAIN, "set_blocks"):
            hass.services.async_remove(DOMAIN, "set_blocks")
        if hass.services.has_service(DOMAIN, "set_rooms"):
            hass.services.async_remove(DOMAIN, "set_rooms")
        if hass.services.has_service(DOMAIN, "set_zones"):
            hass.services.async_remove(DOMAIN, "set_zones")
        if hass.services.has_service(DOMAIN, "set_room_paused"):
            hass.services.async_remove(DOMAIN, "set_room_paused")
        if hass.services.has_service(DOMAIN, "run_block_now"):
            hass.services.async_remove(DOMAIN, "run_block_now")
        if hass.data[DOMAIN].pop("panel_registered", None):
            async_remove_panel(hass, PANEL_URL_PATH)

    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


def _entry_value(entry: ConfigEntry, key: str):
    # The options flow always saves the full set of values. Falling back to data
    # per key would bring back an optional entity the user has cleared.
    return (entry.options or entry.data).get(key)


def _active_profile(hass: HomeAssistant, entry: ConfigEntry) -> str:
    profile_entity = _entry_value(entry, CONF_PROFILE_ENTITY)
    if profile_entity:
        state = hass.states.get(profile_entity)
        if state and state.state == "on":
            return "semester"
    return "normal"


def _state_is_away(state: State | None) -> bool:
    """Nobody home, generically across zone/person/device_tracker/binary_sensor/input_boolean.

    Anything that isn't a recognized 'present' state counts as away - not just
    not_home/off/away - so a person/device_tracker sitting in a custom zone
    (e.g. a "Work" zone, whose state is that zone's name, not "not_home")
    still counts as away. "unknown"/"unavailable" are treated as home instead,
    so a transient tracker hiccup can't spuriously start a cleaning pass.
    """
    if not state:
        return False
    if state.domain == "zone":
        try:
            return int(state.state) == 0
        except ValueError:
            return False
    return state.state not in ("home", "on", "unknown", "unavailable")


def _is_away(hass: HomeAssistant, presence_entity: str) -> bool:
    return _state_is_away(hass.states.get(presence_entity))


def _held_by(hass: HomeAssistant, entry: ConfigEntry) -> list[str]:
    """The chosen helpers (guests, someone home, ...) that currently hold all passes.

    Only an explicit "off" releases the hold: if a helper is missing or unavailable
    it's better to skip a cleaning than to start one with someone asleep at home.
    """
    return [
        entity_id
        for entity_id in _entry_value(entry, CONF_HOLD_ENTITIES) or []
        if (state := hass.states.get(entity_id)) is None or state.state != "off"
    ]


@callback
def _start_new_away(hass: HomeAssistant, store: VacuumSchedulerStore) -> None:
    """Someone is home: what's cleaned first every time is done again next time they leave."""
    if store.data["run_state"]["away_cleaned"]:
        store.data["run_state"]["away_cleaned"] = []
        hass.async_create_task(store.async_save())


def _house_is_empty(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Nobody tracked is home, and no helper says that someone untracked is."""
    return _is_away(hass, _entry_value(entry, CONF_PRESENCE_ENTITY)) and not _held_by(hass, entry)


@callback
def _notify(hass: HomeAssistant) -> None:
    """Refresh the entities the panel reads."""
    hass.bus.async_fire(EVENT_SCHEDULE_UPDATED, {"profile": None})


async def _send_notice(
    hass: HomeAssistant, entry: ConfigEntry, notification_id: str, title: str, message: str
) -> None:
    """Show a notice in Home Assistant, and on the phones etc. chosen in Configure."""
    await hass.services.async_call(
        "persistent_notification",
        "create",
        {"title": title, "message": message, "notification_id": notification_id},
    )
    image = _notice_image(hass, entry)
    # One at a time, so that a phone that's gone doesn't stop the others.
    for entity_id in _entry_value(entry, CONF_NOTIFY_ENTITIES) or []:
        try:
            # notify.send_message can't carry a picture: the phone app's own action can.
            if image and (service := _mobile_app_service(hass, entity_id)):
                await hass.services.async_call(
                    "notify",
                    service,
                    {"title": title, "message": message, "data": {"image": image}},
                    blocking=True,
                )
                continue
            await hass.services.async_call(
                "notify",
                "send_message",
                {"entity_id": entity_id, "title": title, "message": message},
                blocking=True,
            )
        except (HomeAssistantError, vol.Invalid) as err:
            _LOGGER.warning("Vacuum Scheduler: could not notify %s: %s", entity_id, err)


def _notice_image(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """The picture for the notices on phones: the map by default, none, or one of your own."""
    choice = (_entry_value(entry, CONF_NOTICE_IMAGE) or NOTICE_IMAGE_MAP).strip()
    if choice == NOTICE_IMAGE_NONE:
        return None
    if choice != NOTICE_IMAGE_MAP:
        return choice
    chosen = map_image_entity(hass, _entry_value(entry, CONF_VACUUM_ENTITY))
    state = hass.states.get(chosen) if chosen else None
    # Its address carries a token, so the phone can fetch it without signing in.
    return state.attributes.get("entity_picture") if state else None


def map_image_entity(hass: HomeAssistant, vacuum_entity: str | None) -> str | None:
    """The map image of the floor the robot is on, if the vacuum has one."""
    ent_reg = er.async_get(hass)
    vacuum = ent_reg.async_get(vacuum_entity) if vacuum_entity else None
    if vacuum is None or vacuum.device_id is None:
        return None
    images = [
        e for e in er.async_entries_for_device(ent_reg, vacuum.device_id) if e.domain == "image"
    ]
    # With several floors, the one the robot is on; unknown, rather none than the wrong one.
    current = get_current_map_name(hass, vacuum_entity)
    chosen = next(
        (e for e in images if current and (e.name or e.original_name or "").strip() == current),
        images[0] if len(images) == 1 else None,
    )
    return chosen.entity_id if chosen else None


def _mobile_app_service(hass: HomeAssistant, entity_id: str) -> str | None:
    """The phone app's own notify action for one of its notify entities, if it has one."""
    entity = er.async_get(hass).async_get(entity_id)
    if entity is None or entity.platform != "mobile_app" or entity.config_entry_id is None:
        return None
    app_entry = hass.config_entries.async_get_entry(entity.config_entry_id)
    if app_entry is None or not (name := app_entry.data.get("device_name")):
        return None
    service = f"mobile_app_{slugify(name)}"
    return service if hass.services.has_service("notify", service) else None


async def _remind_paused_rooms(hass: HomeAssistant, entry: ConfigEntry, store: VacuumSchedulerStore) -> None:
    """Say so, once, when a room has been turned off for a few days."""
    names = {r["segment_id"]: r["name"] for r in store.data["rooms"]}
    for room, pause in list(store.data["paused"].items()):
        days = (dt_util.now().date() - date.fromisoformat(pause["since"])).days
        if room not in names or pause["notified"] or days < PAUSED_ROOM_REMINDER_DAYS:
            continue
        pause["notified"] = True
        await store.async_save()
        await _send_notice(
            hass,
            entry,
            f"vacuum_scheduler_room_{room}",
            f"{names[room]} städas inte",
            f"{names[room]} har varit avstängt i {days} dagar. Slå på rummet i Vacuum Scheduler när det går att städa igen.",
        )


def _cancel_away_timer(hass: HomeAssistant, entry: ConfigEntry) -> None:
    data = hass.data[DOMAIN].get(entry.entry_id)
    if data and data.get("away_timer_unsub"):
        data["away_timer_unsub"]()
        data["away_timer_unsub"] = None
        data["next_run"] = None
        data["countdown_from"] = None
        _notify(hass)


def _away_delay_seconds(entry: ConfigEntry) -> float:
    delay_minutes = _entry_value(entry, CONF_AWAY_DELAY_MINUTES)
    return 60 * (DEFAULT_AWAY_DELAY_MINUTES if delay_minutes is None else delay_minutes)


def _start_away_timer(hass: HomeAssistant, entry: ConfigEntry, store: VacuumSchedulerStore) -> None:
    """(Re)arm the away-delay countdown, accounting for how long it's already been away."""
    presence_entity = _entry_value(entry, CONF_PRESENCE_ENTITY)
    if not presence_entity or not _house_is_empty(hass, entry):
        return

    _cancel_away_timer(hass, entry)

    state = hass.states.get(presence_entity)
    elapsed = (dt_util.utcnow() - state.last_changed).total_seconds() if state else 0
    total = _away_delay_seconds(entry)
    remaining = max(0, total - elapsed)

    _schedule_profile_run(hass, entry, store, remaining, total)


@callback
def _schedule_profile_run(
    hass: HomeAssistant, entry: ConfigEntry, store: VacuumSchedulerStore, delay: float, total: float | None = None
) -> None:
    """Start the run after delay seconds. The panel shows the countdown out of total."""
    data = hass.data[DOMAIN].get(entry.entry_id)
    if data is None:
        return
    _cancel_away_timer(hass, entry)

    @callback
    def _fire(_now: datetime) -> None:
        data["away_timer_unsub"] = None
        data["next_run"] = None
        data["countdown_from"] = None
        _notify(hass)
        _start_profile_run(hass, entry, store)

    data["away_timer_unsub"] = async_call_later(hass, delay, _fire)
    now = dt_util.utcnow()
    data["next_run"] = now + timedelta(seconds=delay)
    data["countdown_from"] = now - timedelta(seconds=max(0, (total or delay) - delay))
    _notify(hass)


@callback
def _start_profile_run(hass: HomeAssistant, entry: ConfigEntry, store: VacuumSchedulerStore) -> None:
    # Tied to the entry so that a reload/unload cancels a pass that's being tracked.
    entry.async_create_background_task(
        hass, _run_active_profile(hass, entry, store), "vacuum_scheduler profile run"
    )


@callback
def _stop_run(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Someone is home: abort the automatic pass and send the vacuum to its dock.

    Manual passes have no run_task, so they're left alone. The aborted pass isn't
    marked as done and continues where it was the next time the house is empty.
    """
    data = hass.data[DOMAIN][entry.entry_id]
    task = data["run_task"]
    stop_when_home = _entry_value(entry, CONF_STOP_WHEN_HOME)
    if stop_when_home is None:
        stop_when_home = DEFAULT_STOP_WHEN_HOME
    if task is None or not stop_when_home:
        return
    data["run_task"] = None
    vacuum_entity = _entry_value(entry, CONF_VACUUM_ENTITY)

    async def _stop() -> None:
        _LOGGER.info("Vacuum Scheduler: someone is home, sending %s to its dock", vacuum_entity)
        task.cancel()
        await asyncio.wait([task])
        # Stop first, also when docked: a robot that's only in to wash its mop
        # would otherwise go out again and finish the job.
        try:
            await hass.services.async_call("vacuum", "stop", {"entity_id": vacuum_entity}, blocking=True)
        except HomeAssistantError as err:
            _LOGGER.warning("Vacuum Scheduler: vacuum.stop failed: %s", err)
        # Right after stop the robot can refuse to go home, so try again a few times.
        for attempt in range(DOCK_ATTEMPTS):
            if attempt:
                await asyncio.sleep(DOCK_RETRY_SECONDS)
                state = hass.states.get(vacuum_entity)
                if state is not None and state.state in ("returning", "docked"):
                    return
            try:
                await hass.services.async_call(
                    "vacuum", "return_to_base", {"entity_id": vacuum_entity}, blocking=True
                )
            except HomeAssistantError as err:
                _LOGGER.warning("Vacuum Scheduler: vacuum.return_to_base failed: %s", err)

    hass.async_create_task(_stop(), "vacuum_scheduler stop pass")


def _block_profile(store: VacuumSchedulerStore, block: dict) -> str:
    return next((p for p, blocks in store.data["schedules"].items() if any(b["id"] == block["id"] for b in blocks)), "normal")


def _is_due(entry: ConfigEntry, store: VacuumSchedulerStore, profile: str, block: dict) -> bool:
    """Once a day for normal passes, every N days for vacation passes."""
    if not _block_jobs(store, block):
        return False
    last_run = store.data["run_state"]["last_run"].get(block["id"])
    if last_run is None:
        return True
    interval = 1
    if profile == "semester":
        interval = int(_entry_value(entry, CONF_SEMESTER_INTERVAL_DAYS) or DEFAULT_SEMESTER_INTERVAL_DAYS)
    return (dt_util.now().date() - date.fromisoformat(last_run)).days >= interval


def _next_block(entry: ConfigEntry, store: VacuumSchedulerStore, profile: str) -> dict | None:
    """The next pass to run: half-finished ones first, then in the order of the list."""
    progress = store.data["run_state"]["progress"]
    due = [b for b in store.data["schedules"].get(profile, []) if _is_due(entry, store, profile, b)]
    return min(due, key=lambda b: b["id"] not in progress, default=None)


def _drop_stale_progress(store: VacuumSchedulerStore) -> None:
    """Start passes over, instead of continuing, if the vacuum hasn't run for days."""
    run_state = store.data["run_state"]
    for block in (b for blocks in store.data["schedules"].values() for b in blocks):
        if (progress := run_state["progress"].get(block["id"])) is None:
            continue
        limit = block.get("restart_after", DEFAULT_RESTART_AFTER_DAYS)
        last_clean = date.fromisoformat(run_state["last_clean"] or progress["started"])
        if limit and (dt_util.now().date() - last_clean).days >= limit:
            _LOGGER.info("Vacuum Scheduler: no cleaning since %s, block %s starts over", last_clean, block["id"])
            del run_state["progress"][block["id"]]


async def _run_active_profile(hass: HomeAssistant, entry: ConfigEntry, store: VacuumSchedulerStore) -> None:
    """Run all due passes one at a time, for as long as nobody is home."""
    vacuum_entity = _entry_value(entry, CONF_VACUUM_ENTITY)
    lock = hass.data[DOMAIN][entry.entry_id]["run_lock"]
    profile = _active_profile(hass, entry)

    if store.ensure_today():
        await store.async_save()

    if not (_next_block(entry, store, profile) or _each_time_pending(store, profile)) or not _house_is_empty(
        hass, entry
    ):
        return

    vacuum_state = hass.states.get(vacuum_entity)
    if lock.locked() or vacuum_state is None or vacuum_state.state not in ("docked", "idle", "paused"):
        _LOGGER.info("Vacuum Scheduler: %s is busy or unavailable, trying again later", vacuum_entity)
        _schedule_profile_run(hass, entry, store, RETRY_SECONDS)
        return

    data = hass.data[DOMAIN][entry.entry_id]
    async with lock:
        data["run_task"] = asyncio.current_task()
        try:
            _drop_stale_progress(store)
            # What's always cleaned first goes before everything else, also before
            # another pass that's half-finished since yesterday. What's first every
            # time is done each time everyone leaves, also when the pass isn't due.
            for block in list(store.data["schedules"].get(profile, [])):
                if not _each_time_jobs(store, block) and not (
                    _first_jobs(store, block) and _is_due(entry, store, profile, block)
                ):
                    continue
                if not _house_is_empty(hass, entry) or not await _run_block(
                    hass, entry, store, block, first_only=True
                ):
                    return
            # Looked up again each time: finishing what was left from an earlier day
            # makes the same pass due for today.
            ran_schedule = False
            while _house_is_empty(hass, entry) and (block := _next_block(entry, store, profile)):
                ran_schedule = True
                if not await _run_block(hass, entry, store, block):
                    # Interrupted or failed: it continues the next time the house is
                    # empty, so don't start anything else now.
                    return
            # Only when the day's passes got finished now: not after a later run that
            # only did what's cleaned first every time everyone leaves.
            run_state = store.data["run_state"]
            if (
                ran_schedule
                and _next_block(entry, store, profile) is None
                and run_state["done_notified"] != run_state["date"]
            ):
                run_state["done_notified"] = run_state["date"]
                await store.async_save()
                await _send_notice(
                    hass,
                    entry,
                    f"vacuum_scheduler_done_{entry.entry_id}",
                    "Städningen är klar",
                    "Dagens dammsugarschema är klart.",
                )
        finally:
            data["run_task"] = None


def _pick_option(options: list[str], current: str | None, preferred: tuple[str, ...]) -> str | None:
    """Keep the current level if it's a real one, otherwise pick a sensible default."""
    usable = [o for o in options if not o.startswith(("off", "custom"))]
    if current in usable:
        return current
    return next((o for o in preferred if o in usable), usable[0] if usable else None)


async def _apply_clean_mode(hass: HomeAssistant, entry: ConfigEntry, vacuum_entity: str, mode: str) -> None:
    """Set vacuum/mop mode for the pass.

    Newer Roborock models have a "Cleaning mode" select that does exactly this.
    Without it, vacuum-only is mop intensity "off", mop-only is fan speed "off",
    and both is neither of them off.
    """
    if mode_entity := _entry_value(entry, CONF_CLEAN_MODE_ENTITY):
        mode_state = hass.states.get(mode_entity)
        options = (mode_state.attributes.get("options") or []) if mode_state else []
        option = next((o for o in CLEAN_MODE_OPTIONS.get(mode, ()) if o in options), None)
        if option is None:
            _LOGGER.warning("Vacuum Scheduler: %s has no option for mode '%s'", mode_entity, mode)
        elif option != mode_state.state:
            try:
                await hass.services.async_call(
                    "select", "select_option", {"entity_id": mode_entity, "option": option}, blocking=True
                )
            except HomeAssistantError as err:
                _LOGGER.warning("Vacuum Scheduler: could not set mode '%s': %s", mode, err)
        return

    mop_entity = _entry_value(entry, CONF_MOP_INTENSITY_ENTITY)
    mop_state = hass.states.get(mop_entity) if mop_entity else None
    vacuum_state = hass.states.get(vacuum_entity)
    water_options = list(mop_state.attributes.get("options") or []) if mop_state else []
    fan_options = list(vacuum_state.attributes.get("fan_speed_list") or []) if vacuum_state else []

    if mode == "vacuum":
        water = "off" if "off" in water_options else None
    else:
        water = _pick_option(water_options, mop_state.state if mop_state else None, ("medium", "moderate", "standard"))
        if water is None or (mode == "mop" and "off" not in fan_options):
            _LOGGER.warning(
                "Vacuum Scheduler: mode '%s' needs a cleaning mode or mop intensity entity (see Configure)%s - "
                "cleaning with the vacuum's current settings instead",
                mode,
                " and a vacuum with fan speed 'off'" if mode == "mop" else "",
            )
            return

    current_fan = vacuum_state.attributes.get("fan_speed") if vacuum_state else None
    if mode == "mop":
        fan = "off"
    elif current_fan == "off":
        fan = _pick_option(fan_options, None, ("balanced", "standard"))
    else:
        fan = None  # Already vacuuming: leave the user's chosen suction alone.

    try:
        if fan and fan != current_fan:
            await hass.services.async_call(
                "vacuum", "set_fan_speed", {"entity_id": vacuum_entity, "fan_speed": fan}, blocking=True
            )
        if water and water != mop_state.state:
            await hass.services.async_call(
                "select", "select_option", {"entity_id": mop_entity, "option": water}, blocking=True
            )
    except HomeAssistantError as err:
        _LOGGER.warning("Vacuum Scheduler: could not set mode '%s': %s", mode, err)


def _setting_entities(hass: HomeAssistant, entry: ConfigEntry, vacuum_entity: str) -> dict[str, str | None]:
    """The robot's selects for the mop settings a pass can choose."""
    return {
        "water": _entry_value(entry, CONF_MOP_INTENSITY_ENTITY)
        or _device_sensor(hass, vacuum_entity, translation_key="mop_intensity", domain="select"),
        "mop_route": _device_sensor(hass, vacuum_entity, translation_key="mop_mode", domain="select"),
    }


def clean_options(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, list[str]]:
    """What the robot offers for suction, mop intensity and mop mode, for the panel."""
    vacuum_entity = _entry_value(entry, CONF_VACUUM_ENTITY)
    if not vacuum_entity:
        return {}

    def real(options) -> list[str]:
        return [o for o in options or [] if not o.startswith(("off", "custom"))]

    vacuum = hass.states.get(vacuum_entity)
    options = {"suction": real(vacuum.attributes.get("fan_speed_list")) if vacuum else []}
    for key, entity_id in _setting_entities(hass, entry, vacuum_entity).items():
        state = hass.states.get(entity_id) if entity_id else None
        options[key] = real(state.attributes.get("options")) if state else []
    return {key: values for key, values in options.items() if values}


async def _apply_clean_settings(
    hass: HomeAssistant, entry: ConfigEntry, vacuum_entity: str, block: dict, mode: str
) -> None:
    """Suction, mop intensity and mop mode chosen for the pass. Unset ones are left as they are."""
    calls: list[tuple[str, str, dict]] = []
    vacuum = hass.states.get(vacuum_entity)
    suction = block.get("suction")
    if (
        mode != "mop"
        and suction
        and vacuum
        and suction in (vacuum.attributes.get("fan_speed_list") or [])
        and suction != vacuum.attributes.get("fan_speed")
    ):
        calls.append(("vacuum", "set_fan_speed", {"entity_id": vacuum_entity, "fan_speed": suction}))
    if mode != "vacuum":
        for key, entity_id in _setting_entities(hass, entry, vacuum_entity).items():
            state = hass.states.get(entity_id) if entity_id else None
            option = block.get(key)
            if state and option and option in (state.attributes.get("options") or []) and option != state.state:
                calls.append(("select", "select_option", {"entity_id": entity_id, "option": option}))
    for domain, service, data in calls:
        try:
            await hass.services.async_call(domain, service, data, blocking=True)
        except HomeAssistantError as err:
            _LOGGER.warning("Vacuum Scheduler: could not set %s: %s", data, err)


async def _clean_once(
    hass: HomeAssistant,
    vacuum_entity: str,
    command: str,
    params: list,
    start_now_above: int = 0,
    dock: dict | None = None,
) -> bool:
    """Send one segment or zone clean and follow it until the robot is done. True if it finished.

    `vacuum.send_command` only waits for the command to be sent, so completion has
    to be read from the entity state. Docked isn't done by itself: the robot also
    visits the dock mid-job to wash the mop or empty the bin, so it has to stay there
    for a while. Docking after a pause or an error means the job was aborted.
    """
    states: asyncio.Queue[str] = asyncio.Queue()

    @callback
    def _on_state(event: Event) -> None:
        old_state, new_state = event.data.get("old_state"), event.data.get("new_state")
        if new_state is None or new_state.state in ("unknown", "unavailable"):
            return
        if old_state is None or old_state.state != new_state.state:
            states.put_nowait(new_state.state)

    async def _next_state(timeout: float) -> str | None:
        try:
            return await asyncio.wait_for(states.get(), timeout=max(0, timeout))
        except asyncio.TimeoutError:
            return None

    # Subscribe before sending, so a fast 'cleaning' report can't be missed.
    unsub = async_track_state_change_event(hass, [vacuum_entity], _on_state)
    try:
        try:
            await hass.services.async_call(
                "vacuum",
                "send_command",
                {
                    "entity_id": vacuum_entity,
                    "command": command,
                    "params": params,
                },
                blocking=True,
            )
        except HomeAssistantError as err:
            _LOGGER.warning("Vacuum Scheduler: could not start %s: %s", vacuum_entity, err)
            return False

        start_deadline = hass.loop.time() + CYCLE_START_GRACE_SECONDS
        state: str | None = None
        while state != "cleaning":
            state = await _next_state(start_deadline - hass.loop.time())
            if state is None:
                _LOGGER.warning("Vacuum Scheduler: %s never reported 'cleaning'", vacuum_entity)
                return False

        deadline = hass.loop.time() + CYCLE_COMPLETE_TIMEOUT_SECONDS
        aborted = False
        while True:
            remaining = deadline - hass.loop.time()
            at_rest = state in ("docked", "idle")
            if dock is not None:
                # Back in the dock after cleaning, only waiting to be sure it's done.
                dock["back_in_dock"] = at_rest and not aborted
            if state == "cleaning":
                aborted = False
            elif state in ("paused", "error"):
                aborted = True
                remaining = min(remaining, PAUSED_GIVE_UP_SECONDS)
            elif at_rest:
                remaining = min(remaining, CYCLE_SETTLE_SECONDS)
                quick = remaining
                if start_now_above and not aborted:
                    quick = min(remaining, QUICK_SETTLE_SECONDS)
                new_state = await _next_state(quick)
                if new_state is None and quick < remaining:
                    battery = _battery(hass, vacuum_entity)
                    if battery is not None and battery > start_now_above and _just_charging(hass, vacuum_entity):
                        return True
                    new_state = await _next_state(remaining - quick)
                if new_state is None:
                    if not aborted:
                        return True
                    _LOGGER.warning(
                        "Vacuum Scheduler: cleaning was not completed (%s is '%s')", vacuum_entity, state
                    )
                    return False
                state = new_state
                continue

            new_state = await _next_state(remaining)
            if new_state is None:
                if at_rest and not aborted:
                    return True
                _LOGGER.warning(
                    "Vacuum Scheduler: cleaning was not completed (%s is '%s')", vacuum_entity, state
                )
                return False
            state = new_state
    finally:
        unsub()


async def _run_block(
    hass: HomeAssistant,
    entry: ConfigEntry,
    store: VacuumSchedulerStore,
    block: dict,
    manual: bool = False,
    first_only: bool = False,
) -> bool:
    """Run one pass to the end. Returns False if it was interrupted or failed.

    A manual run ignores presence and the dedupe, and never counts as the block's
    own automatic run.
    """
    data = hass.data[DOMAIN][entry.entry_id]
    data["current_block"] = block["id"]
    _notify(hass)
    try:
        return await _run_block_jobs(hass, entry, store, block, manual, first_only)
    finally:
        data["current_block"] = None
        _notify(hass)


def _device_sensor(
    hass: HomeAssistant, vacuum_entity: str, translation_key=None, device_class=None, domain="sensor"
) -> str | None:
    """A sensor (or other entity) of the same robot, found by what it is rather than by its name."""
    registry = er.async_get(hass)
    vacuum = registry.async_get(vacuum_entity)
    if vacuum is None or vacuum.device_id is None:
        return None
    return next(
        (
            e.entity_id
            for e in er.async_entries_for_device(registry, vacuum.device_id)
            if e.domain == domain
            and (translation_key is None or e.translation_key == translation_key)
            and (device_class is None or (e.device_class or e.original_device_class) == device_class)
        ),
        None,
    )


def _progress_entity(hass: HomeAssistant, vacuum_entity: str) -> str | None:
    """The Roborock 'cleaning progress' sensor, in percent of the job."""
    return _device_sensor(hass, vacuum_entity, translation_key="clean_percent")


def _battery(hass: HomeAssistant, vacuum_entity: str) -> int | None:
    if sensor := _device_sensor(hass, vacuum_entity, device_class="battery"):
        return _percent(hass.states.get(sensor))
    vacuum = hass.states.get(vacuum_entity)
    level = vacuum.attributes.get("battery_level") if vacuum else None
    try:
        return int(level)
    except (TypeError, ValueError):
        return None


def _just_charging(hass: HomeAssistant, vacuum_entity: str) -> bool:
    """True if the robot is only charging in the dock, not emptying the bin or washing the mop."""
    sensor = _device_sensor(hass, vacuum_entity, translation_key="status")
    state = hass.states.get(sensor) if sensor else None
    return state is not None and state.state in CHARGING_STATES


async def _wait_for_charge(
    hass: HomeAssistant, store: VacuumSchedulerStore, vacuum_entity: str, data: dict | None = None
) -> None:
    """Let a nearly flat robot charge up before the next job."""
    settings = store.data["settings"]
    battery = _battery(hass, vacuum_entity)
    if not settings["charge_below"] or battery is None or battery >= settings["charge_below"]:
        return
    sensor = _device_sensor(hass, vacuum_entity, device_class="battery")
    watched = [sensor or vacuum_entity]
    charged = asyncio.Event()

    @callback
    def _check(_event: Event | None = None) -> None:
        level = _battery(hass, vacuum_entity)
        if level is None or level >= settings["charge_until"]:
            charged.set()

    _LOGGER.info("Vacuum Scheduler: battery at %s%%, charging to %s%% first", battery, settings["charge_until"])
    unsub = async_track_state_change_event(hass, watched, _check)
    if data is not None:
        data["charging_to"] = settings["charge_until"]
        _notify(hass)
    try:
        _check()
        try:
            await asyncio.wait_for(charged.wait(), timeout=CHARGE_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            _LOGGER.warning("Vacuum Scheduler: %s didn't charge up, going on anyway", vacuum_entity)
    finally:
        unsub()
        if data is not None:
            data["charging_to"] = None
            _notify(hass)


def _percent(state) -> int | None:
    try:
        return max(0, min(100, int(float(state.state))))
    except (AttributeError, TypeError, ValueError):
        return None


async def _clean_job(
    hass: HomeAssistant,
    data: dict,
    vacuum_entity: str,
    job: dict,
    command: str,
    params: list,
    start_now_above: int = 0,
) -> bool:
    """Clean one room or zone. Returns whether it finished.

    The rounds it got through are put in job["rounds_done"], also when the run is
    cancelled because someone came home.

    The robot doesn't say which round it's on, only how far it is. If the figure
    starts over while it's still cleaning, each start-over is a finished round;
    otherwise it's taken as the share of the whole job. Either way it's rounded
    down: rather one round too many than one too few.
    """
    progress_entity = _progress_entity(hass, vacuum_entity)
    rounds = job["rounds"]
    dock: dict = {}
    best = 0  # Highest since the last start-over.
    restarts = 0

    @callback
    def _on_progress(event: Event) -> None:
        nonlocal best, restarts
        percent = _percent(event.data.get("new_state"))
        vacuum = hass.states.get(vacuum_entity)
        # It also goes back to 0 when the robot heads home: only a drop while it
        # cleans is a new round.
        if percent is None or vacuum is None or vacuum.state != "cleaning":
            return
        if best >= 50 and percent <= best - 30:
            restarts += 1
            best = 0
        best = max(best, percent)
        job["percent"] = best
        _notify(hass)

    unsub = async_track_state_change_event(hass, [progress_entity], _on_progress) if progress_entity else None
    data["current_job"] = job
    _notify(hass)
    finished = False
    try:
        finished = await _clean_once(hass, vacuum_entity, command, params, start_now_above, dock)
    finally:
        if unsub:
            unsub()
        data["current_job"] = None
        _notify(hass)
        # Someone came home while it was already back in the dock after cleaning:
        # that's done if it's only charging there, and not so low that it may have
        # come back to charge halfway. Without the status sensor a mop wash looks
        # the same, so it isn't counted then.
        battery = _battery(hass, vacuum_entity)
        done_anyway = (
            dock.get("back_in_dock")
            and _just_charging(hass, vacuum_entity)
            and (battery is None or battery > CHARGED_ENOUGH)
        )
        job["rounds_done"] = (
            rounds if finished or done_anyway else min(rounds - 1, restarts or best * rounds // 100)
        )
    return finished


def _cleaned_today(run_state: dict, key: str, mode: str) -> bool:
    """Whether a room or zone was already cleaned today the way this pass would.

    Mopping after vacuuming isn't the same job twice; both at once covers either.
    """
    if key not in run_state["cleaned_rooms"]:
        return False
    # Cleaned by a version that didn't keep the mode: take it as done.
    done = set(run_state["cleaned_modes"].get(key, ["vacuum_mop"]))
    return mode in done or "vacuum_mop" in done or (mode == "vacuum_mop" and {"vacuum", "mop"} <= done)


def _block_jobs(
    store: VacuumSchedulerStore, block: dict, current_map: int | None = None
) -> dict[str, tuple[str, Callable[[int], list]]]:
    """One vacuum command per room and zone, so that finished ones can be ticked off.

    The params are a function of the number of rounds: the robot does them all in one
    go, without going back to the dock in between.

    Rooms that are turned off are left out. With current_map, zones drawn on another floor are left out: the robot would
    take their coordinates to be on the floor it's on.
    """
    known_rooms = {r["segment_id"] for r in store.data["rooms"]} - set(store.data["paused"])
    zone_coords = {
        z["id"]: z["coords"]
        for z in store.data["zones"]
        if current_map is None or z.get("map") in (None, current_map)
    }
    return {
        **{
            r: ("app_segment_clean", lambda n, r=r: [{"segments": [int(r)], "repeat": n}])
            for r in block.get("rooms", [])
            if r in known_rooms
        },
        **{
            # Zones share the bookkeeping with rooms, whose ids are plain numbers.
            f"zone:{z}": ("app_zoned_clean", lambda n, c=zone_coords[z]: [[*c, n]])
            for z in block.get("zones", [])
            if z in zone_coords
        },
    }


def _first_jobs(store: VacuumSchedulerStore, block: dict) -> list[str]:
    """The rooms and zones in a pass that are cleaned first: once a day, or every time."""
    first = {*(block.get("first") or []), *(block.get("first_each_time") or [])}
    return [k for k in _block_jobs(store, block) if k in first]


def _each_time_jobs(store: VacuumSchedulerStore, block: dict) -> list[str]:
    """The rooms and zones cleaned first every time everyone leaves, not just once a day."""
    return [k for k in _block_jobs(store, block) if k in (block.get("first_each_time") or [])]


def _each_time_pending(store: VacuumSchedulerStore, profile: str) -> bool:
    done = store.data["run_state"]["away_cleaned"]
    return any(
        k not in done and k not in store.data["paused"]
        for b in store.data["schedules"].get(profile, [])
        for k in _each_time_jobs(store, b)
    )


def _block_cycles(block: dict) -> int:
    return max(MIN_CYCLES, min(MAX_CYCLES, block.get("cycles") or DEFAULT_CYCLES))


def remaining_jobs(store: VacuumSchedulerStore) -> dict[str, list[str]]:
    """Rooms and zones left in each half-finished pass, for the panel."""
    progress = store.data["run_state"]["progress"]
    return {
        b["id"]: [
            k
            for k in _block_jobs(store, b)
            if k not in _first_jobs(store, b) and progress[b["id"]]["done"].get(k, 0) < _block_cycles(b)
        ]
        for blocks in store.data["schedules"].values()
        for b in blocks
        if b["id"] in progress
    }


async def _run_block_jobs(
    hass: HomeAssistant,
    entry: ConfigEntry,
    store: VacuumSchedulerStore,
    block: dict,
    manual: bool,
    first_only: bool,
) -> bool:
    vacuum_entity = _entry_value(entry, CONF_VACUUM_ENTITY)
    store.ensure_today()
    run_state = store.data["run_state"]
    cycles = _block_cycles(block)
    mode = block.get("mode") or DEFAULT_CLEAN_MODE

    # Continue an interrupted pass, also from an earlier day. A manual run always
    # does everything and leaves the automatic pass's progress alone. So do the jobs
    # that always go first: they're done anew each day.
    keep_progress = not manual and not first_only
    progress = {"started": run_state["date"], "done": {}}
    if keep_progress:
        progress = run_state["progress"].get(block["id"], progress)

    first = True
    jobs = _block_jobs(store, block, get_current_map(hass, vacuum_entity))
    if len(jobs) < len(_block_jobs(store, block)):
        _LOGGER.warning("Vacuum Scheduler: skipping zones in block %s that are on another map", block["id"])
    first_keys = _first_jobs(store, block)
    each_time = _each_time_jobs(store, block)
    if first_only and not _is_due(entry, store, _block_profile(store, block), block):
        first_keys = each_time
    if manual:
        keys = sorted(jobs, key=lambda k: k not in first_keys)
    else:
        keys = [k for k in jobs if (k in first_keys) == first_only]
    for key in keys:
        command, params = jobs[key]
        store.ensure_today()
        job_date = run_state["date"]
        done = progress["done"].get(key, 0)
        if key in each_time and not manual:
            if key in run_state["away_cleaned"]:
                continue
        elif done >= cycles or (not manual and _cleaned_today(run_state, key, mode)):
            continue
        if key in store.data["paused"]:
            continue  # Turned off since the pass started.
        await _wait_for_charge(hass, store, vacuum_entity, hass.data[DOMAIN][entry.entry_id])
        if not first and not manual and not _house_is_empty(hass, entry):
            _LOGGER.info("Vacuum Scheduler: someone is home, stopping block %s", block["id"])
            return False
        # Every time: the robot can fall back to its own mode after a job.
        await _apply_clean_mode(hass, entry, vacuum_entity, mode)
        await _apply_clean_settings(hass, entry, vacuum_entity, block, mode)
        first = False
        # All rounds in one command. Stopped halfway, the rounds it got through are
        # counted from how far into the job it was, and the rest are done next time.
        rounds = cycles - done
        _LOGGER.info("Vacuum Scheduler: block %s, cleaning %s, %d round(s)", block["id"], key, rounds)
        job = {"key": key, "rounds": rounds, "percent": None, "rounds_done": 0}
        try:
            await _clean_job(
                hass,
                hass.data[DOMAIN][entry.entry_id],
                vacuum_entity,
                job,
                command,
                params(rounds),
                store.data["settings"]["start_now_above"],
            )
        finally:
            # Also when the run is cancelled because someone came home.
            if job["rounds_done"]:
                progress["done"][key] = done + job["rounds_done"]
                if keep_progress:
                    run_state["progress"][block["id"]] = progress
                if job["rounds_done"] < rounds:
                    _LOGGER.info(
                        "Vacuum Scheduler: %s stopped after %d of %d round(s)", key, job["rounds_done"], rounds
                    )
                else:
                    # A job that ran past midnight belongs to the day it started.
                    store.ensure_today()
                if job["rounds_done"] == rounds and run_state["date"] == job_date:
                    run_state["cleaned_rooms"] = sorted({*run_state["cleaned_rooms"], key})
                    run_state["cleaned_modes"][key] = sorted({*run_state["cleaned_modes"].get(key, []), mode})
                if job["rounds_done"] == rounds and key in each_time:
                    run_state["away_cleaned"] = sorted({*run_state["away_cleaned"], key})
                await store.async_save()
                _notify(hass)
        if job["rounds_done"] < rounds:
            return False

    if keep_progress:
        run_state["last_run"][block["id"]] = progress["started"]
        run_state["progress"].pop(block["id"], None)
        known = {b["id"] for blocks in store.data["schedules"].values() for b in blocks}
        for tracker in ("last_run", "progress"):
            run_state[tracker] = {k: v for k, v in run_state[tracker].items() if k in known}
    await store.async_save()
    return True
