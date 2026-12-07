"""Vacuum Scheduler - drag-built, presence-triggered room cleaning for a Roborock vacuum."""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime
from pathlib import Path

import voluptuous as vol
from homeassistant.components.frontend import add_extra_js_url, async_remove_panel
from homeassistant.components.panel_custom import async_register_panel
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, ServiceCall, State, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.storage import Store
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from .const import (
    CARD_ELEMENT_NAME,
    CARD_FILENAME,
    CONF_AWAY_DELAY_MINUTES,
    CONF_MOP_INTENSITY_ENTITY,
    CONF_PRESENCE_ENTITY,
    CONF_PROFILE_ENTITY,
    CONF_SEMESTER_INTERVAL_DAYS,
    CONF_VACUUM_ENTITY,
    CYCLE_COMPLETE_TIMEOUT_SECONDS,
    CYCLE_SETTLE_SECONDS,
    CYCLE_START_GRACE_SECONDS,
    DAILY_CHECK_HOUR,
    DEFAULT_AWAY_DELAY_MINUTES,
    DEFAULT_CLEAN_MODE,
    DEFAULT_CYCLES,
    DEFAULT_SEMESTER_INTERVAL_DAYS,
    DOMAIN,
    EVENT_SCHEDULE_UPDATED,
    MAX_CYCLES,
    MIN_CYCLES,
    PANEL_ICON,
    PANEL_TITLE,
    PANEL_URL_PATH,
    PAUSED_GIVE_UP_SECONDS,
    RETRY_SECONDS,
    STATIC_URL_BASE,
    STORAGE_KEY,
    STORAGE_VERSION,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["sensor"]

SET_BLOCKS_SCHEMA = vol.Schema({vol.Required("profile"): cv.string, vol.Required("blocks"): list})
SET_ROOMS_SCHEMA = vol.Schema({vol.Required("rooms"): list})


def _empty_data() -> dict:
    return {
        "rooms": [],
        "schedules": {"normal": [], "semester": []},
        "run_state": {"date": None, "cleaned_rooms": [], "last_run": {}},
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

    async def async_save(self) -> None:
        await self._store.async_save(self.data)

    def ensure_today(self) -> bool:
        """Reset the daily room dedupe if the date has rolled over. Returns True if changed."""
        today = dt_util.now().date().isoformat()
        run_state = self.data["run_state"]
        if run_state.get("date") != today:
            run_state["date"] = today
            run_state["cleaned_rooms"] = []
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


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    hass.data.setdefault(DOMAIN, {})

    if "panel_registered" not in hass.data[DOMAIN]:
        await _async_register_frontend(hass)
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
    }

    async def handle_set_blocks(call: ServiceCall) -> None:
        store.data.setdefault("schedules", {})[call.data["profile"]] = call.data["blocks"]
        await store.async_save()
        hass.bus.async_fire(EVENT_SCHEDULE_UPDATED, {"profile": call.data["profile"]})

    async def handle_set_rooms(call: ServiceCall) -> None:
        store.data["rooms"] = call.data["rooms"]
        await store.async_save()
        hass.bus.async_fire(EVENT_SCHEDULE_UPDATED, {"profile": None})

    async def handle_run_block_now(call: ServiceCall) -> None:
        block = next(
            (b for b in store.data["schedules"].get(call.data["profile"], []) if b["id"] == call.data["block_id"]),
            None,
        )
        if block is None:
            raise ServiceValidationError(f"No block {call.data['block_id']} in profile {call.data['profile']}")
        lock = hass.data[DOMAIN][entry.entry_id]["run_lock"]
        if lock.locked():
            raise ServiceValidationError("A cleaning pass is already running")

        async def _run() -> None:
            async with lock:
                await _run_segment_clean(hass, entry, store, block, manual=True)

        # A pass takes as long as the robot does; don't hold the service call open.
        entry.async_create_background_task(hass, _run(), "vacuum_scheduler manual pass")

    # Single-instance integration: register services once per setup lifecycle.
    if not hass.services.has_service(DOMAIN, "set_blocks"):
        hass.services.async_register(DOMAIN, "set_blocks", handle_set_blocks, schema=SET_BLOCKS_SCHEMA)
    if not hass.services.has_service(DOMAIN, "set_rooms"):
        hass.services.async_register(DOMAIN, "set_rooms", handle_set_rooms, schema=SET_ROOMS_SCHEMA)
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
            if new_state is None:
                return
            was_away = _state_is_away(event.data.get("old_state"))
            if not _state_is_away(new_state):
                _cancel_away_timer(hass, entry)
            elif not was_away:
                # Only on the home -> away transition: attribute updates (GPS) and
                # moves between zones while away must not restart the countdown.
                _start_away_timer(hass, entry, store)

        unsub_presence = async_track_state_change_event(hass, [presence_entity], _on_presence_change)

        # Already away when HA (re)starts - pick up the countdown where it
        # would have been, instead of waiting a full fresh delay.
        _start_away_timer(hass, entry, store)

        # Presence never changes during a trip, so vacation passes also need a
        # daily nudge to run more than once.
        @callback
        def _daily_check(_now: datetime) -> None:
            if _active_profile(hass, entry) != "semester" or not _is_away(hass, presence_entity):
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

    # Error notifications: tell the person if the vacuum errors out mid-schedule.
    vacuum_entity = _entry_value(entry, CONF_VACUUM_ENTITY)
    unsub_error = None
    if vacuum_entity:
        async def _on_vacuum_state(event: Event) -> None:
            new_state = event.data.get("new_state")
            if new_state and new_state.state == "error":
                error_desc = new_state.attributes.get("error") or "okänt fel"
                await hass.services.async_call(
                    "persistent_notification",
                    "create",
                    {
                        "title": "Dammsugarschema avbrutet",
                        "message": f"{vacuum_entity} rapporterade ett fel under städning: {error_desc}",
                        "notification_id": f"vacuum_scheduler_error_{entry.entry_id}",
                    },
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


def _cancel_away_timer(hass: HomeAssistant, entry: ConfigEntry) -> None:
    data = hass.data[DOMAIN].get(entry.entry_id)
    if data and data.get("away_timer_unsub"):
        data["away_timer_unsub"]()
        data["away_timer_unsub"] = None


def _start_away_timer(hass: HomeAssistant, entry: ConfigEntry, store: VacuumSchedulerStore) -> None:
    """(Re)arm the away-delay countdown, accounting for how long it's already been away."""
    presence_entity = _entry_value(entry, CONF_PRESENCE_ENTITY)
    if not presence_entity or not _is_away(hass, presence_entity):
        return

    _cancel_away_timer(hass, entry)

    delay_minutes = _entry_value(entry, CONF_AWAY_DELAY_MINUTES)
    if delay_minutes is None:
        delay_minutes = DEFAULT_AWAY_DELAY_MINUTES

    state = hass.states.get(presence_entity)
    elapsed = (dt_util.utcnow() - state.last_changed).total_seconds() if state else 0
    remaining = max(0, delay_minutes * 60 - elapsed)

    _schedule_profile_run(hass, entry, store, remaining)


@callback
def _schedule_profile_run(
    hass: HomeAssistant, entry: ConfigEntry, store: VacuumSchedulerStore, delay: float
) -> None:
    data = hass.data[DOMAIN].get(entry.entry_id)
    if data is None:
        return
    _cancel_away_timer(hass, entry)

    @callback
    def _fire(_now: datetime) -> None:
        data["away_timer_unsub"] = None
        _start_profile_run(hass, entry, store)

    data["away_timer_unsub"] = async_call_later(hass, delay, _fire)


@callback
def _start_profile_run(hass: HomeAssistant, entry: ConfigEntry, store: VacuumSchedulerStore) -> None:
    # Tied to the entry so that a reload/unload cancels a pass that's being tracked.
    entry.async_create_background_task(
        hass, _run_active_profile(hass, entry, store), "vacuum_scheduler profile run"
    )


def _is_due(entry: ConfigEntry, store: VacuumSchedulerStore, profile: str, block: dict) -> bool:
    """Once a day for normal passes, every N days for vacation passes."""
    if not block.get("rooms"):
        return False
    last_run = store.data["run_state"]["last_run"].get(block["id"])
    if last_run is None:
        return True
    interval = 1
    if profile == "semester":
        interval = int(_entry_value(entry, CONF_SEMESTER_INTERVAL_DAYS) or DEFAULT_SEMESTER_INTERVAL_DAYS)
    return (dt_util.now().date() - date.fromisoformat(last_run)).days >= interval


async def _run_active_profile(hass: HomeAssistant, entry: ConfigEntry, store: VacuumSchedulerStore) -> None:
    """Run all due passes one at a time, for as long as nobody is home."""
    presence_entity = _entry_value(entry, CONF_PRESENCE_ENTITY)
    vacuum_entity = _entry_value(entry, CONF_VACUUM_ENTITY)
    lock = hass.data[DOMAIN][entry.entry_id]["run_lock"]
    profile = _active_profile(hass, entry)

    if store.ensure_today():
        await store.async_save()

    blocks = [b for b in store.data["schedules"].get(profile, []) if _is_due(entry, store, profile, b)]
    if not blocks or not _is_away(hass, presence_entity):
        return

    vacuum_state = hass.states.get(vacuum_entity)
    if lock.locked() or vacuum_state is None or vacuum_state.state not in ("docked", "idle", "paused"):
        _LOGGER.info("Vacuum Scheduler: %s is busy or unavailable, trying again later", vacuum_entity)
        _schedule_profile_run(hass, entry, store, RETRY_SECONDS)
        return

    async with lock:
        for block in blocks:
            if not _is_away(hass, presence_entity):
                return
            if not await _run_segment_clean(hass, entry, store, block):
                # Interrupted or failed: leave it due, so it runs again the next
                # time the house is empty, and don't start anything else now.
                return


def _pick_option(options: list[str], current: str | None, preferred: tuple[str, ...]) -> str | None:
    """Keep the current level if it's a real one, otherwise pick a sensible default."""
    usable = [o for o in options if not o.startswith(("off", "custom"))]
    if current in usable:
        return current
    return next((o for o in preferred if o in usable), usable[0] if usable else None)


async def _apply_clean_mode(hass: HomeAssistant, entry: ConfigEntry, vacuum_entity: str, mode: str) -> None:
    """Set suction and water flow for the pass.

    Roborock has no single mode switch in HA: vacuum-only is mop intensity "off",
    mop-only is fan speed "off", and both is neither of them off.
    """
    mop_entity = _entry_value(entry, CONF_MOP_INTENSITY_ENTITY)
    mop_state = hass.states.get(mop_entity) if mop_entity else None
    vacuum_state = hass.states.get(vacuum_entity)
    water_options = list(mop_state.attributes.get("options") or []) if mop_state else []
    fan_options = list(vacuum_state.attributes.get("fan_speed_list") or []) if vacuum_state else []

    if mode == "vacuum":
        water = "off" if "off" in water_options else None
    else:
        water = _pick_option(water_options, mop_state.state if mop_state else None, ("medium", "moderate"))
        if water is None or (mode == "mop" and "off" not in fan_options):
            _LOGGER.warning(
                "Vacuum Scheduler: mode '%s' needs a mop intensity entity (see Configure)%s - "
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


async def _clean_segments_once(hass: HomeAssistant, vacuum_entity: str, segment_ids: list[str]) -> bool:
    """Send one segment clean and follow it until the robot is done. True if it finished.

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
                    "command": "app_segment_clean",
                    "params": [int(s) for s in segment_ids],
                },
                blocking=True,
            )
        except (HomeAssistantError, ValueError) as err:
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
            if state == "cleaning":
                aborted = False
            elif state in ("paused", "error"):
                aborted = True
                remaining = min(remaining, PAUSED_GIVE_UP_SECONDS)
            elif at_rest:
                remaining = min(remaining, CYCLE_SETTLE_SECONDS)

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


async def _run_segment_clean(
    hass: HomeAssistant,
    entry: ConfigEntry,
    store: VacuumSchedulerStore,
    block: dict,
    manual: bool = False,
) -> bool:
    """Run one pass to the end. Returns False if it was interrupted or failed.

    A manual run ignores presence and the dedupe, and never counts as the block's
    own automatic run.
    """
    vacuum_entity = _entry_value(entry, CONF_VACUUM_ENTITY)
    presence_entity = _entry_value(entry, CONF_PRESENCE_ENTITY)
    store.ensure_today()
    run_state = store.data["run_state"]
    started_on = run_state["date"]
    room_map = {r["segment_id"]: r["name"] for r in store.data.get("rooms", [])}

    already_cleaned = set() if manual else set(run_state["cleaned_rooms"])
    segment_ids = [rid for rid in block.get("rooms", []) if rid in room_map and rid not in already_cleaned]

    if segment_ids:
        mode = block.get("mode") or DEFAULT_CLEAN_MODE
        cycles = max(MIN_CYCLES, min(MAX_CYCLES, block.get("cycles") or DEFAULT_CYCLES))
        _LOGGER.info(
            "Vacuum Scheduler: starting segment clean for rooms %s x%d (block %s, mode=%s)",
            [room_map[s] for s in segment_ids],
            cycles,
            block["id"],
            mode,
        )
        await _apply_clean_mode(hass, entry, vacuum_entity, mode)

        for cycle in range(cycles):
            if cycle and not manual and not _is_away(hass, presence_entity):
                _LOGGER.info("Vacuum Scheduler: someone came home, stopping block %s", block["id"])
                return False
            if not await _clean_segments_once(hass, vacuum_entity, segment_ids):
                return False
    else:
        _LOGGER.info("Vacuum Scheduler: block %s has no rooms left to clean today", block["id"])

    # A pass that ran past midnight belongs to the day it started.
    store.ensure_today()
    if run_state["date"] == started_on:
        run_state["cleaned_rooms"] = sorted(set(run_state["cleaned_rooms"]) | set(segment_ids))
    if not manual:
        run_state["last_run"][block["id"]] = started_on
        known = {b["id"] for blocks in store.data["schedules"].values() for b in blocks}
        run_state["last_run"] = {k: v for k, v in run_state["last_run"].items() if k in known}
    await store.async_save()
    return True
