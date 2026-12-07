"""Vacuum Scheduler - drag-built, presence-triggered room cleaning for a Roborock vacuum."""
from __future__ import annotations

import asyncio
import logging
from datetime import date
from pathlib import Path

import voluptuous as vol
from homeassistant.components.frontend import add_extra_js_url, async_remove_panel
from homeassistant.components.panel_custom import async_register_panel
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, ServiceCall, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CARD_ELEMENT_NAME,
    CARD_FILENAME,
    CONF_AWAY_DELAY_MINUTES,
    CONF_PRESENCE_ENTITY,
    CONF_PROFILE_ENTITY,
    CONF_VACUUM_ENTITY,
    CYCLE_COMPLETE_TIMEOUT_SECONDS,
    CYCLE_START_GRACE_SECONDS,
    DEFAULT_AWAY_DELAY_MINUTES,
    DEFAULT_CLEAN_MODE,
    DEFAULT_CYCLES,
    DOMAIN,
    EVENT_SCHEDULE_UPDATED,
    MAX_CYCLES,
    MIN_CYCLES,
    PANEL_ICON,
    PANEL_TITLE,
    PANEL_URL_PATH,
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
        "run_state": {"date": None, "triggered_blocks": [], "cleaned_rooms": []},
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
            self.data.setdefault("run_state", _empty_data()["run_state"])

    async def async_save(self) -> None:
        await self._store.async_save(self.data)

    def ensure_today(self) -> bool:
        """Reset the daily dedupe trackers if the date has rolled over. Returns True if changed."""
        today = date.today().isoformat()
        run_state = self.data["run_state"]
        if run_state.get("date") != today:
            run_state["date"] = today
            run_state["triggered_blocks"] = []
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

    module_url = f"{STATIC_URL_BASE}/{CARD_FILENAME}"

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

    hass.data[DOMAIN][entry.entry_id] = {"store": store, "entry": entry, "away_timer_unsub": None}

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
        if block:
            await _run_segment_clean(hass, entry, store, block, ignore_dedupe=True)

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
        async def _on_presence_change(event: Event) -> None:
            if event.data.get("new_state") is None:
                return
            if _is_away(hass, presence_entity):
                _start_away_timer(hass, entry, store)
            else:
                _cancel_away_timer(hass, entry)

        unsub_presence = async_track_state_change_event(hass, [presence_entity], _on_presence_change)

        # Already away when HA (re)starts - pick up the countdown where it
        # would have been, instead of waiting a full fresh delay.
        _start_away_timer(hass, entry, store)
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
    return entry.options.get(key, entry.data.get(key))


def _active_profile(hass: HomeAssistant, entry: ConfigEntry) -> str:
    profile_entity = _entry_value(entry, CONF_PROFILE_ENTITY)
    if profile_entity:
        state = hass.states.get(profile_entity)
        if state and state.state == "on":
            return "semester"
    return "normal"


def _is_away(hass: HomeAssistant, presence_entity: str) -> bool:
    """Nobody home, generically across zone/person/device_tracker/binary_sensor/input_boolean.

    Anything that isn't a recognized 'present' state counts as away - not just
    not_home/off/away - so a person/device_tracker sitting in a custom zone
    (e.g. a "Work" zone, whose state is that zone's name, not "not_home")
    still counts as away. "unknown"/"unavailable" are treated as home instead,
    so a transient tracker hiccup can't spuriously start a cleaning pass.
    """
    state = hass.states.get(presence_entity)
    if not state:
        return False
    if presence_entity.startswith("zone."):
        try:
            return int(state.state) == 0
        except ValueError:
            return False
    if state.state in ("unknown", "unavailable"):
        return False
    return state.state not in ("home", "on")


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

    async def _fire(_now) -> None:
        data = hass.data[DOMAIN].get(entry.entry_id)
        if data:
            data["away_timer_unsub"] = None
        if not _is_away(hass, presence_entity):
            return
        await _run_active_profile(hass, entry, store)

    data = hass.data[DOMAIN].get(entry.entry_id)
    if data is not None:
        data["away_timer_unsub"] = async_call_later(hass, remaining, _fire)


async def _run_active_profile(hass: HomeAssistant, entry: ConfigEntry, store: VacuumSchedulerStore) -> None:
    if store.ensure_today():
        await store.async_save()

    profile = _active_profile(hass, entry)
    run_state = store.data["run_state"]

    for block in store.data["schedules"].get(profile, []):
        if block["id"] in run_state["triggered_blocks"]:
            continue
        await _run_segment_clean(hass, entry, store, block)


async def _apply_clean_mode(hass: HomeAssistant, vacuum_entity: str, mode: str) -> None:
    """Single spot to wire up mop-vs-vacuum mode once you know your model's exact command.

    Roborock's mop/vacuum-only selection is model- and integration-specific
    (the core 'Roborock' integration and the community
    humbertogontijo/homeassistant-roborock fork use different services and
    parameter names for this). Left as a no-op for the default 'vacuum' mode;
    fill in the real `hass.services.async_call(...)` here for 'mop' /
    'vacuum_mop' once you've found the right command for your model.
    """
    return


async def _wait_for_cycle_complete(hass: HomeAssistant, vacuum_entity: str) -> None:
    """Wait for the vacuum to start, then finish, a segment-clean cycle.

    `vacuum.send_command` with blocking=True only waits for HA to confirm the
    command was sent, not for the robot to actually finish cleaning - so firing
    the next app_segment_clean cycle right after would just interrupt/restart
    the same pass instead of repeating it. Wait for a real 'cleaning' -> done
    transition instead, with a timeout so a stuck/unreported state can't hang
    the schedule forever.
    """
    started = asyncio.Event()
    finished = asyncio.Event()

    @callback
    def _on_state(event: Event) -> None:
        new_state = event.data.get("new_state")
        if not new_state:
            return
        if new_state.state == "cleaning":
            started.set()
        elif started.is_set():
            finished.set()

    unsub = async_track_state_change_event(hass, [vacuum_entity], _on_state)
    try:
        try:
            await asyncio.wait_for(started.wait(), timeout=CYCLE_START_GRACE_SECONDS)
        except asyncio.TimeoutError:
            _LOGGER.warning(
                "Vacuum Scheduler: %s never reported 'cleaning' after app_segment_clean, "
                "starting next cycle without waiting",
                vacuum_entity,
            )
            return
        try:
            await asyncio.wait_for(finished.wait(), timeout=CYCLE_COMPLETE_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            _LOGGER.warning(
                "Vacuum Scheduler: timed out waiting for %s to finish cleaning, starting next cycle anyway",
                vacuum_entity,
            )
    finally:
        unsub()


async def _run_segment_clean(
    hass: HomeAssistant,
    entry: ConfigEntry,
    store: VacuumSchedulerStore,
    block: dict,
    ignore_dedupe: bool = False,
) -> None:
    vacuum_entity = _entry_value(entry, CONF_VACUUM_ENTITY)
    if not vacuum_entity:
        _LOGGER.warning("Vacuum Scheduler: no vacuum entity configured, skipping block %s", block["id"])
        return

    run_state = store.data["run_state"]
    room_map = {r["segment_id"]: r["name"] for r in store.data.get("rooms", [])}

    already_cleaned = set(run_state["cleaned_rooms"]) if not ignore_dedupe else set()
    segment_ids = [rid for rid in block.get("rooms", []) if rid in room_map and rid not in already_cleaned]

    if not ignore_dedupe:
        # Only a real presence-triggered run should count against the once-per-day
        # limit - a manual run_block_now test must never suppress the block's
        # actual automatic run later that day.
        run_state["triggered_blocks"].append(block["id"])
        await store.async_save()

    if not segment_ids:
        _LOGGER.info(
            "Vacuum Scheduler: block %s skipped - all its rooms were already cleaned today", block["id"]
        )
        return

    mode = block.get("mode") or DEFAULT_CLEAN_MODE
    cycles = block.get("cycles") or DEFAULT_CYCLES
    cycles = max(MIN_CYCLES, min(MAX_CYCLES, cycles))

    if mode != "vacuum":
        _LOGGER.warning(
            "Vacuum Scheduler: block %s wants mode '%s' but the device command for mop/vacuum+mop "
            "hasn't been wired up yet - running a normal vacuum pass instead. See _apply_clean_mode().",
            block["id"],
            mode,
        )
    await _apply_clean_mode(hass, vacuum_entity, mode)

    _LOGGER.info(
        "Vacuum Scheduler: starting segment clean for rooms %s x%d (block %s, mode=%s)",
        [room_map[s] for s in segment_ids],
        cycles,
        block["id"],
        mode,
    )

    for cycle in range(cycles):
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
        if cycle < cycles - 1:
            await _wait_for_cycle_complete(hass, vacuum_entity)

    run_state["cleaned_rooms"] = list(set(run_state["cleaned_rooms"]) | set(segment_ids))
    await store.async_save()
