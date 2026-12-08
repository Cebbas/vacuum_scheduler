"""Tests for when passes run, and what counts as a finished pass."""
import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_mock_service,
)

import custom_components.vacuum_scheduler as vs
from custom_components.vacuum_scheduler.const import DOMAIN

VACUUM = "vacuum.robot"
HOME = "zone.home"
SWITCH = "input_boolean.semester"
MOP = "select.mop_intensity"
ROOMS = [{"segment_id": "16", "name": "Kök"}, {"segment_id": "17", "name": "Hall"}]
DATA = {
    "vacuum_entity": VACUUM,
    "presence_entity": HOME,
    "away_delay_minutes": 10,
    "profile_entity": SWITCH,
    "rooms": ROOMS,
}


def block(block_id, rooms, cycles=1, mode="vacuum"):
    return {"id": block_id, "rooms": rooms, "cycles": cycles, "mode": mode}


@pytest.fixture(autouse=True)
def _setup(enable_custom_integrations):
    with (
        patch.object(vs, "_async_register_frontend", AsyncMock()),
        patch.object(vs, "async_remove_panel"),
        patch.object(vs, "CYCLE_SETTLE_SECONDS", 0.05),
        patch.object(vs, "PAUSED_GIVE_UP_SECONDS", 0.05),
        patch.object(vs, "CYCLE_START_GRACE_SECONDS", 0.3),
    ):
        yield


@pytest.fixture
async def start(hass):
    """Set up the integration with someone home and the vacuum docked."""
    for dep in ("frontend", "http", "panel_custom"):
        hass.config.components.add(dep)
    async_mock_service(hass, "persistent_notification", "create")
    hass.states.async_set(HOME, "1")
    hass.states.async_set(SWITCH, "off")
    hass.states.async_set(
        VACUUM, "docked", {"fan_speed": "turbo", "fan_speed_list": ["off", "balanced", "turbo"]}
    )
    hass.states.async_set(MOP, "off", {"options": ["off", "low", "medium"]})

    async def _start(normal=(), semester=(), options=None, **data):
        entry = MockConfigEntry(domain=DOMAIN, data={**DATA, **data}, options=options or {})
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        for profile, blocks in (("normal", normal), ("semester", semester)):
            await hass.services.async_call(
                DOMAIN, "set_blocks", {"profile": profile, "blocks": list(blocks)}, blocking=True
            )
        return entry

    return _start


@pytest.fixture
def sent(hass):
    return async_mock_service(hass, "vacuum", "send_command")


def segments(sent):
    return [c.data["params"] for c in sent]


async def tick(seconds=0.02):
    await asyncio.sleep(seconds)


async def leave(hass):
    hass.states.async_set(HOME, "0")
    await tick()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=11))
    await tick()


async def robot(hass, *states):
    attributes = hass.states.get(VACUUM).attributes
    for state in states:
        hass.states.async_set(VACUUM, state, attributes)
        await tick(0.01)


def run_state(hass, entry):
    return hass.data[DOMAIN][entry.entry_id]["store"].data["run_state"]


async def test_passes_run_one_after_another(hass, start, sent):
    entry = await start([block("a", ["16"]), block("b", ["17"])])
    await leave(hass)
    await robot(hass, "cleaning")
    await tick(0.1)
    assert segments(sent) == [[16]]
    assert run_state(hass, entry)["cleaned_rooms"] == []

    await robot(hass, "returning", "docked")
    await tick(0.1)
    assert segments(sent) == [[16], [17]]
    assert run_state(hass, entry)["cleaned_rooms"] == ["16"]

    await robot(hass, "cleaning", "returning", "docked")
    await tick(0.1)
    assert run_state(hass, entry)["cleaned_rooms"] == ["16", "17"]
    assert set(run_state(hass, entry)["last_run"]) == {"a", "b"}


async def clean(hass):
    """Let the robot finish the job it was just given."""
    await robot(hass, "cleaning", "returning", "docked")
    await tick(0.1)


async def interrupt(hass):
    await robot(hass, "cleaning")
    hass.states.async_set(HOME, "1")
    await robot(hass, "paused", "returning", "docked")
    await tick(0.1)


async def test_interrupted_pass_continues_where_it_was(hass, start, sent):
    entry = await start([block("a", ["16", "17"], cycles=2)])
    await leave(hass)
    await clean(hass)
    await clean(hass)
    await clean(hass)
    assert segments(sent) == [[16], [16], [17], [17]]
    await interrupt(hass)
    status = hass.states.get("sensor.vacuum_scheduler_status")
    assert status.attributes["remaining"] == {"a": ["17"]}

    # Progress survives a restart, and only the last cycle is left.
    assert await hass.config_entries.async_reload(entry.entry_id)
    sent.clear()
    await leave(hass)
    await clean(hass)
    assert segments(sent) == [[17]]
    assert run_state(hass, entry)["progress"] == {}
    assert run_state(hass, entry)["last_run"] == {"a": run_state(hass, entry)["date"]}


async def test_leftovers_from_yesterday_run_before_todays_pass(hass, start, sent):
    entry = await start([block("x", ["17"]), block("a", ["16", "17"])])
    state = run_state(hass, entry)
    yesterday = (dt_util.now().date() - timedelta(days=1)).isoformat()
    state["progress"]["a"] = {"started": yesterday, "done": {"16": 1}}
    await leave(hass)
    await clean(hass)  # 17, left from yesterday
    await clean(hass)  # 16, today's pass; 17 is already done today
    assert segments(sent) == [[17], [16]]
    assert run_state(hass, entry)["last_run"] == {"x": state["date"], "a": state["date"]}
    assert run_state(hass, entry)["progress"] == {}


async def test_manual_run_leaves_progress_alone(hass, start, sent):
    entry = await start([block("a", ["16", "17"])])
    saved = {"started": run_state(hass, entry)["date"], "done": {"16": 1}}
    run_state(hass, entry)["progress"]["a"] = saved
    await hass.services.async_call(
        DOMAIN, "run_block_now", {"profile": "normal", "block_id": "a"}, blocking=True
    )
    await tick()
    await clean(hass)
    await clean(hass)
    assert segments(sent) == [[16], [17]]
    assert run_state(hass, entry)["progress"] == {"a": {"started": saved["started"], "done": {"16": 1}}}


async def test_dock_visit_mid_job_is_not_completion(hass, start, sent):
    await start([block("a", ["16"], cycles=2)])
    await leave(hass)
    await robot(hass, "cleaning", "returning", "docked", "cleaning")
    await tick(0.1)
    assert len(sent) == 1
    await robot(hass, "returning", "docked")
    await tick(0.1)
    assert len(sent) == 2


@pytest.mark.parametrize("stop", ["paused", "error"])
async def test_interrupted_pass_stops_and_runs_next_time(hass, start, sent, stop):
    entry = await start([block("a", ["16"], cycles=2), block("b", ["17"])], stop_when_home=False)
    await leave(hass)
    await robot(hass, "cleaning")
    hass.states.async_set(HOME, "1")
    await robot(hass, stop, "returning", "docked")
    await tick(0.1)
    assert len(sent) == 1
    assert run_state(hass, entry)["cleaned_rooms"] == []
    assert run_state(hass, entry)["last_run"] == {}

    await leave(hass)
    assert segments(sent) == [[16], [16]]


async def test_no_new_cycle_when_someone_is_home(hass, start, sent):
    await start([block("a", ["16"], cycles=2)], stop_when_home=False)
    await leave(hass)
    await robot(hass, "cleaning")
    hass.states.async_set(HOME, "1")
    await robot(hass, "returning", "docked")
    await tick(0.1)
    assert len(sent) == 1


async def test_vacuum_that_never_starts_is_not_counted(hass, start, sent):
    entry = await start([block("a", ["16"])])
    await leave(hass)
    await tick(0.4)
    assert len(sent) == 1
    assert run_state(hass, entry)["last_run"] == {}


async def test_runs_once_a_day(hass, start, sent):
    await start([block("a", ["16"])])
    await leave(hass)
    await robot(hass, "cleaning", "returning", "docked")
    await tick(0.1)
    hass.states.async_set(HOME, "1")
    await tick()
    await leave(hass)
    assert len(sent) == 1


async def test_busy_vacuum_is_retried(hass, start, sent):
    await start([block("a", ["16"])])
    await robot(hass, "cleaning")
    await leave(hass)
    assert len(sent) == 0
    await robot(hass, "docked")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=20))
    await tick()
    assert len(sent) == 1


@pytest.mark.parametrize(("interval", "days_ago", "due"), [(1, 0, False), (1, 1, True), (3, 2, False), (3, 3, True)])
async def test_vacation_interval(hass, start, interval, days_ago, due):
    b = block("s", ["16"])
    entry = await start(semester=[b], semester_interval_days=interval)
    store = hass.data[DOMAIN][entry.entry_id]["store"]
    day = dt_util.now().date() - timedelta(days=days_ago)
    store.data["run_state"]["last_run"]["s"] = day.isoformat()
    assert vs._is_due(entry, store, "semester", b) is due


@pytest.mark.parametrize(("switch", "expected"), [("on", [[16]]), ("off", [])])
async def test_daily_check_only_runs_vacation_passes(hass, start, sent, switch, expected):
    captured = []
    with patch.object(
        vs, "async_track_time_change", side_effect=lambda h, cb, **kw: captured.append(cb) or (lambda: None)
    ):
        await start([block("n", ["17"])], [block("s", ["16"])])
    hass.states.async_set(SWITCH, switch)
    hass.states.async_set(HOME, "0")
    await tick()
    # The away countdown is still pending: leave it to that.
    captured[0](dt_util.now())
    await tick()
    assert segments(sent) == []
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    vs._cancel_away_timer(hass, entry)
    captured[0](dt_util.now())
    await tick()
    assert segments(sent) == expected


async def test_manual_run(hass, start, sent):
    entry = await start([block("a", ["16"])])
    call = {"profile": "normal", "block_id": "a"}
    await hass.services.async_call(DOMAIN, "run_block_now", call, blocking=True)
    await tick()
    assert segments(sent) == [[16]]
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "run_block_now", call, blocking=True)
    await robot(hass, "cleaning", "returning", "docked")
    await tick(0.1)
    assert run_state(hass, entry)["last_run"] == {}


@pytest.mark.parametrize(
    ("mode", "fan", "water"),
    [("vacuum", [], []), ("mop", ["off"], ["medium"]), ("vacuum_mop", [], ["medium"])],
)
async def test_clean_mode(hass, start, sent, mode, fan, water):
    fan_calls = async_mock_service(hass, "vacuum", "set_fan_speed")
    water_calls = async_mock_service(hass, "select", "select_option")
    await start([block("a", ["16"], mode=mode)], mop_intensity_entity=MOP)
    await leave(hass)
    assert [c.data["fan_speed"] for c in fan_calls] == fan
    assert [c.data["option"] for c in water_calls] == water
    assert len(sent) == 1


@pytest.mark.parametrize(
    ("mode", "expected"), [("vacuum", ["vacuum"]), ("mop", ["mop"]), ("vacuum_mop", [])]
)
async def test_clean_mode_select_is_preferred(hass, start, sent, mode, expected):
    fan_calls = async_mock_service(hass, "vacuum", "set_fan_speed")
    select_calls = async_mock_service(hass, "select", "select_option")
    hass.states.async_set(
        "select.mode", "vac_and_mop", {"options": ["vacuum", "vac_and_mop", "mop", "custom"]}
    )
    await start(
        [block("a", ["16"], mode=mode)], mop_intensity_entity=MOP, clean_mode_entity="select.mode"
    )
    await leave(hass)
    assert [c.data["option"] for c in select_calls] == expected
    assert all(c.data["entity_id"] == "select.mode" for c in select_calls)
    assert fan_calls == []
    assert len(sent) == 1


async def test_vacuum_mode_restores_suction_after_mopping(hass, start, sent):
    fan_calls = async_mock_service(hass, "vacuum", "set_fan_speed")
    hass.states.async_set(VACUUM, "docked", {"fan_speed": "off", "fan_speed_list": ["off", "balanced"]})
    await start([block("a", ["16"])], mop_intensity_entity=MOP)
    await leave(hass)
    assert [c.data["fan_speed"] for c in fan_calls] == ["balanced"]


async def test_cleared_profile_switch_stays_cleared(hass, start):
    options = {k: v for k, v in DATA.items() if k != "profile_entity"}
    entry = await start(options=options)
    hass.states.async_set(SWITCH, "on")
    assert vs._active_profile(hass, entry) == "normal"


async def test_upgrade_from_old_storage(hass, start, hass_storage):
    hass_storage["vacuum_scheduler_data"] = {
        "version": 1,
        "key": "vacuum_scheduler_data",
        "data": {
            "rooms": ROOMS,
            "schedules": {"normal": [], "semester": []},
            "run_state": {"date": "2026-01-01", "triggered_blocks": ["a"], "cleaned_rooms": ["16"]},
        },
    }
    entry = await start()
    assert run_state(hass, entry)["last_run"] == {}
    assert run_state(hass, entry)["cleaned_rooms"] == []


ZONE = {"id": "z1", "name": "Matbord", "coords": [26000, 27000, 24000, 25000]}
GUESTS = "input_boolean.guests"
KIDS = "input_boolean.someone_home"
HOLD = {"hold_entities": [GUESTS, KIDS]}


@pytest.fixture
def helpers(hass):
    hass.states.async_set(GUESTS, "off")
    hass.states.async_set(KIDS, "off")


async def set_helper(hass, entity_id, value):
    hass.states.async_set(entity_id, value)
    await tick()


async def test_rooms_then_zones(hass, start, sent):
    entry = await start([{**block("a", ["16"]), "zones": ["z1", "deleted"]}])
    await hass.services.async_call(DOMAIN, "set_zones", {"zones": [ZONE]}, blocking=True)
    await leave(hass)
    await robot(hass, "cleaning", "returning", "docked")
    await tick(0.1)
    assert [c.data["command"] for c in sent] == ["app_segment_clean", "app_zoned_clean"]
    assert sent[1].data["params"] == [[24000, 25000, 26000, 27000, 1]]

    # Interrupted during the zone: the finished room isn't cleaned again.
    await robot(hass, "cleaning", "paused", "docked")
    await tick(0.1)
    assert run_state(hass, entry)["last_run"] == {}
    hass.states.async_set(HOME, "1")
    await tick()
    await leave(hass)
    assert [c.data["command"] for c in sent][2:] == ["app_zoned_clean"]


async def test_zone_without_area_is_rejected(hass, start):
    await start()
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "set_zones", {"zones": [{**ZONE, "coords": [1, 2, 1, 4]}]}, blocking=True
        )


@pytest.mark.parametrize("helper", [GUESTS, KIDS])
@pytest.mark.parametrize("state", ["on", "unavailable"])
async def test_helper_holds_passes(hass, start, sent, helpers, helper, state):
    await start([block("a", ["16"])], **HOLD)
    await set_helper(hass, helper, state)
    status = hass.states.get("sensor.vacuum_scheduler_status")
    assert (status.state, status.attributes["held_by"]) == ("held", [helper])
    await leave(hass)
    assert len(sent) == 0

    await set_helper(hass, helper, "off")
    assert len(sent) == 0
    assert hass.states.get("sensor.vacuum_scheduler_status").state == "countdown"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=11))
    await tick()
    assert len(sent) == 1
    assert hass.states.get("sensor.vacuum_scheduler_status").state == "running"


async def test_all_helpers_must_be_off(hass, start, sent, helpers):
    await start([block("a", ["16"])], **HOLD)
    await set_helper(hass, GUESTS, "on")
    await set_helper(hass, KIDS, "on")
    await leave(hass)
    await set_helper(hass, GUESTS, "off")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=11))
    await tick()
    assert len(sent) == 0


async def test_helper_cancels_countdown_and_next_cycle(hass, start, sent, helpers):
    await start([block("a", ["16"], cycles=2)], stop_when_home=False, **HOLD)
    hass.states.async_set(HOME, "0")
    await tick()
    await set_helper(hass, KIDS, "on")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=11))
    await tick()
    assert len(sent) == 0

    await set_helper(hass, KIDS, "off")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=11))
    await tick()
    await robot(hass, "cleaning")
    await set_helper(hass, KIDS, "on")
    await robot(hass, "returning", "docked")
    await tick(0.1)
    assert len(sent) == 1


async def test_helper_already_on_at_startup(hass, start, sent, helpers):
    hass.states.async_set(KIDS, "on")
    hass.states.async_set(HOME, "0")
    await start([block("a", ["16"])], **HOLD)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=11))
    await tick()
    assert len(sent) == 0


@pytest.fixture
def stops(hass):
    calls = []
    for service in ("stop", "return_to_base"):
        hass.services.async_register("vacuum", service, lambda call: calls.append(call.service))
    return calls


@pytest.mark.parametrize("trigger", [(HOME, "1"), (KIDS, "on")])
@pytest.mark.parametrize("vacuum_state", ["cleaning", "docked"])
async def test_coming_home_sends_vacuum_to_dock(hass, start, sent, stops, helpers, trigger, vacuum_state):
    entry = await start([block("a", ["16"], cycles=2), block("b", ["17"])], **HOLD)
    await leave(hass)
    await robot(hass, "cleaning")
    if vacuum_state == "docked":  # in to wash the mop
        await robot(hass, "returning", "docked")
    hass.states.async_set(*trigger)
    await tick()
    assert stops == ["stop", "return_to_base"]
    await robot(hass, "returning", "docked")
    await tick(0.1)
    assert len(sent) == 1
    assert run_state(hass, entry)["last_run"] == {}
    assert run_state(hass, entry)["cleaned_rooms"] == []
    assert hass.states.get("sensor.vacuum_scheduler_status").attributes["current_block"] is None

    # Empty again: the aborted room is cleaned again.
    hass.states.async_set(KIDS, "off")
    await leave(hass)
    assert segments(sent) == [[16], [16]]


async def test_tracker_dropout_does_not_stop_vacuum(hass, start, sent, stops):
    await start([block("a", ["16"])])
    await leave(hass)
    await robot(hass, "cleaning")
    hass.states.async_set(HOME, "unavailable")
    await tick()
    assert stops == []


async def test_coming_home_leaves_manual_pass_alone(hass, start, sent, stops):
    await start([block("a", ["16"])])
    hass.states.async_set(HOME, "0")
    await tick()
    await hass.services.async_call(
        DOMAIN, "run_block_now", {"profile": "normal", "block_id": "a"}, blocking=True
    )
    await robot(hass, "cleaning")
    hass.states.async_set(HOME, "1")
    await tick()
    assert stops == []


async def test_coming_home_without_a_pass_does_nothing(hass, start, stops):
    await start([block("a", ["16"])])
    hass.states.async_set(HOME, "0")
    await tick()
    await robot(hass, "cleaning")  # started from the Roborock app
    hass.states.async_set(HOME, "1")
    await tick()
    assert stops == []


async def test_zone_on_another_floor_is_skipped(hass, start, sent):
    entry = await start([{**block("a", []), "zones": ["z1", "z2"]}])
    zones = [{**ZONE, "map": 1, "map_name": "Uppe"}, {**ZONE, "id": "z2", "map": 0}]
    await hass.services.async_call(DOMAIN, "set_zones", {"zones": zones}, blocking=True)
    with patch.object(vs, "get_current_map", return_value=0):
        await leave(hass)
        await clean(hass)
    assert len(sent) == 1
    assert run_state(hass, entry)["cleaned_rooms"] == ["zone:z2"]
    assert "a" in run_state(hass, entry)["last_run"]
