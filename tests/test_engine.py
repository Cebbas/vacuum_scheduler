from homeassistant.exceptions import HomeAssistantError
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
        patch.object(vs, "DOCK_RETRY_SECONDS", 0.05),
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
    """What each command cleaned: the room ids, or a zone's corners, without the rounds."""
    return [
        p[0]["segments"] if isinstance(p[0], dict) else [c[:4] for c in p]
        for p in (c.data["params"] for c in sent)
    ]


def rounds(sent):
    return [p[0]["repeat"] if isinstance(p[0], dict) else p[0][4] for p in (c.data["params"] for c in sent)]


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
    # Both rounds in one command, without going back to the dock in between.
    assert segments(sent) == [[16], [17]]
    assert rounds(sent) == [2, 2]
    await interrupt(hass)
    status = hass.states.get("sensor.vacuum_scheduler_status")
    assert status.attributes["remaining"] == {"a": ["17"]}

    # Progress survives a restart. The interrupted room is done over, all rounds.
    assert await hass.config_entries.async_reload(entry.entry_id)
    sent.clear()
    await leave(hass)
    await clean(hass)
    assert segments(sent) == [[17]]
    assert rounds(sent) == [2]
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


async def test_rounds_left_from_an_older_version_are_finished(hass, start, sent):
    entry = await start([block("a", ["16"], cycles=3)])
    run_state(hass, entry)["progress"] = {"a": {"started": run_state(hass, entry)["date"], "done": {"16": 1}}}
    await leave(hass)
    assert rounds(sent) == [2]


PROGRESS = "sensor.robot_cleaning_progress"
BATTERY = "sensor.robot_battery"
STATUS = "sensor.robot_status"


@pytest.fixture
def progress_sensor(hass):
    """The Roborock 'cleaning progress' sensor, on the same device as the vacuum."""
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    owner = MockConfigEntry(domain="roborock")
    owner.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(config_entry_id=owner.entry_id, identifiers={("roborock", "x")})
    registry = er.async_get(hass)
    # Registered before the vacuum's state is set, or the id would get a suffix.
    vacuum = hass.states.get(VACUUM)
    hass.states.async_remove(VACUUM)
    for domain, object_id, key, device_class in (
        ("vacuum", "robot", "roborock", None),
        ("sensor", "robot_cleaning_progress", "clean_percent", None),
        ("sensor", "robot_battery", None, "battery"),
        ("sensor", "robot_status", "status", None),
    ):
        registry.async_get_or_create(
            domain, "roborock", object_id, config_entry=owner, device_id=device.id,
            suggested_object_id=object_id, translation_key=key, original_device_class=device_class,
        )
    hass.states.async_set(VACUUM, vacuum.state, vacuum.attributes)
    hass.states.async_set(PROGRESS, "0")
    hass.states.async_set(BATTERY, "100")
    hass.states.async_set(STATUS, "charging")


async def interrupt_at(hass, *percents):
    await robot(hass, "cleaning")
    for percent in percents:
        hass.states.async_set(PROGRESS, str(percent))
        await tick(0.01)
    hass.states.async_set(HOME, "1")
    await robot(hass, "paused", "returning", "docked")
    hass.states.async_set(PROGRESS, "0")
    await tick(0.1)


@pytest.mark.parametrize(
    ("percents", "left"),
    [
        ((10, 20, 30), 3),  # Still in the first of three rounds.
        ((20, 50, 60), 2),  # Over a third of the whole job: one round done.
        ((40, 80, 10, 40), 2),  # Started over once while cleaning: one round done.
        ((40, 80, 5, 90, 5), 1),  # Started over twice.
        ((99,), 1),  # Nearly done, but the last round is never taken as done.
    ],
)
async def test_interrupted_job_continues_with_the_rounds_left(hass, start, sent, progress_sensor, percents, left):
    entry = await start([block("a", ["16"], cycles=3)])
    await leave(hass)
    await interrupt_at(hass, *percents)
    assert rounds(sent) == [3]
    sent.clear()
    await leave(hass)
    assert rounds(sent) == [left]
    await clean(hass)
    assert run_state(hass, entry)["cleaned_rooms"] == ["16"]


async def test_status_shows_how_far_the_job_is(hass, start, sent, progress_sensor):
    await start([block("a", ["16"], cycles=2)])
    await leave(hass)
    await robot(hass, "cleaning")
    hass.states.async_set(PROGRESS, "42")
    await tick()
    status = hass.states.get("sensor.vacuum_scheduler_status")
    assert status.attributes["current_job"] == {"key": "16", "rounds": 2, "percent": 42, "rounds_done": 0}
    await clean(hass)
    assert hass.states.get("sensor.vacuum_scheduler_status").attributes["current_job"] is None


@pytest.fixture
def slow_settle():
    """A dock wait long enough to tell apart from the quick one."""
    with patch.object(vs, "CYCLE_SETTLE_SECONDS", 0.6), patch.object(vs, "QUICK_SETTLE_SECONDS", 0.05):
        yield


@pytest.mark.parametrize(
    ("battery", "status", "quick"),
    [("90", "charging", True), ("80", "charging", False), ("90", "emptying_the_bin", False)],
)
async def test_full_battery_starts_the_next_job_straight_away(
    hass, start, sent, progress_sensor, slow_settle, battery, status, quick
):
    await start([block("a", ["16", "17"])])
    await leave(hass)
    hass.states.async_set(BATTERY, battery)
    hass.states.async_set(STATUS, status)
    await robot(hass, "cleaning", "returning", "docked")
    await tick(0.2)
    assert len(sent) == (2 if quick else 1)
    await tick(0.6)
    assert len(sent) == 2


async def test_quick_start_can_be_turned_off(hass, start, sent, progress_sensor, slow_settle):
    await start([block("a", ["16", "17"])])
    await hass.services.async_call(DOMAIN, "set_settings", {"start_now_above": 0}, blocking=True)
    await leave(hass)
    await robot(hass, "cleaning", "returning", "docked")
    await tick(0.2)
    assert len(sent) == 1


async def test_low_battery_charges_before_the_next_job(hass, start, sent, progress_sensor):
    entry = await start([block("a", ["16", "17"])])
    await leave(hass)
    hass.states.async_set(BATTERY, "20")
    await clean(hass)
    assert len(sent) == 1
    hass.states.async_set(BATTERY, "34")
    await tick(0.1)
    assert len(sent) == 1
    status = hass.states.get("sensor.vacuum_scheduler_status").attributes
    assert (status["charging_to"], status["battery_entity"]) == (35, BATTERY)
    hass.states.async_set(BATTERY, "35")
    await tick(0.1)
    assert len(sent) == 2
    assert hass.states.get("sensor.vacuum_scheduler_status").attributes["charging_to"] is None
    await clean(hass)
    assert run_state(hass, entry)["cleaned_rooms"] == ["16", "17"]


async def test_settings_are_checked_and_shown(hass, start):
    await start()
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "set_settings", {"charge_below": 40, "charge_until": 30}, blocking=True
        )
    await hass.services.async_call(DOMAIN, "set_settings", {"charge_until": 50}, blocking=True)
    rooms = hass.states.get("sensor.vacuum_scheduler_rooms")
    assert rooms.attributes["settings"] == {"start_now_above": 80, "charge_below": 25, "charge_until": 50}


@pytest.mark.parametrize(
    ("status", "battery", "counted"),
    [("charging", "90", True), ("washing_the_mop", "90", False), ("charging", "20", False)],
)
async def test_coming_home_after_it_docked_counts_the_job(
    hass, start, sent, progress_sensor, slow_settle, status, battery, counted
):
    entry = await start([block("a", ["16", "17"], cycles=3)])
    await hass.services.async_call(DOMAIN, "set_settings", {"start_now_above": 0, "charge_below": 0}, blocking=True)
    await leave(hass)
    hass.states.async_set(STATUS, status)
    hass.states.async_set(BATTERY, battery)
    await robot(hass, "cleaning", "returning", "docked")
    hass.states.async_set(HOME, "1")
    await tick(0.1)
    assert run_state(hass, entry)["cleaned_rooms"] == (["16"] if counted else [])
    hass.states.async_set(STATUS, "charging")
    hass.states.async_set(BATTERY, "100")
    sent.clear()
    await leave(hass)
    assert segments(sent) == ([[17]] if counted else [[16]])


async def test_mopping_after_vacuuming_the_same_day(hass, start, sent):
    entry = await start([block("a", ["16"]), block("b", ["16"], mode="mop"), block("c", ["16"])])
    await leave(hass)
    await clean(hass)
    await clean(hass)
    await tick(0.1)
    # The second vacuum pass is skipped: that's already done today.
    assert segments(sent) == [[16], [16]]
    assert run_state(hass, entry)["cleaned_modes"] == {"16": ["mop", "vacuum"]}


async def test_dock_visit_mid_job_is_not_completion(hass, start, sent):
    await start([block("a", ["16", "17"])])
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


async def test_clean_mode_is_set_again_every_job(hass, start, sent):
    """The robot can go back to its own mode after a job; set it before each one."""
    select_calls = async_mock_service(hass, "select", "select_option")
    options = {"options": ["vacuum", "vac_and_mop", "mop", "custom"]}
    hass.states.async_set("select.mode", "vac_and_mop", options)
    await start([block("a", ["16", "17"])], clean_mode_entity="select.mode")
    await leave(hass)
    assert len(sent) == 1
    hass.states.async_set("select.mode", "vac_and_mop", options)
    await robot(hass, "cleaning", "returning", "docked")
    await tick(0.1)
    assert len(sent) == 2
    assert [c.data["option"] for c in select_calls] == ["vacuum", "vacuum"]


async def test_pass_sets_its_suction_and_mop_settings(hass, start, sent):
    calls = async_mock_service(hass, "vacuum", "set_fan_speed")
    selects = async_mock_service(hass, "select", "select_option")
    hass.states.async_set("select.mode", "vac_and_mop", {"options": ["vacuum", "vac_and_mop", "mop", "custom"]})
    hass.states.async_set(MOP, "low", {"options": ["off", "low", "medium", "custom"]})
    pass_ = {**block("a", ["16"], mode="vacuum_mop"), "suction": "balanced", "water": "medium", "mop_route": "x"}
    await start([pass_], mop_intensity_entity=MOP, clean_mode_entity="select.mode")
    options = hass.states.get("sensor.vacuum_scheduler_status").attributes["clean_options"]
    assert options == {"suction": ["balanced", "turbo"], "water": ["low", "medium"]}
    await leave(hass)
    assert [c.data["fan_speed"] for c in calls] == ["balanced"]
    # An option the robot doesn't have is left out.
    assert [(c.data["entity_id"], c.data["option"]) for c in selects] == [(MOP, "medium")]
    assert len(sent) == 1


async def test_vacuum_only_pass_leaves_the_mop_alone(hass, start, sent):
    calls = async_mock_service(hass, "vacuum", "set_fan_speed")
    selects = async_mock_service(hass, "select", "select_option")
    pass_ = {**block("a", ["16"]), "suction": "turbo", "water": "medium"}
    await start([pass_], mop_intensity_entity=MOP)
    await leave(hass)
    # Already on turbo, and the mop is off for vacuuming.
    assert calls == []
    assert [c.data["option"] for c in selects] == []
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
    entry = await start([{**block("a", ["16"], cycles=3), "zones": ["z1", "deleted"]}])
    await hass.services.async_call(DOMAIN, "set_zones", {"zones": [ZONE]}, blocking=True)
    await leave(hass)
    await robot(hass, "cleaning", "returning", "docked")
    await tick(0.1)
    assert [c.data["command"] for c in sent] == ["app_segment_clean", "app_zoned_clean"]
    assert sent[0].data["params"] == [{"segments": [16], "repeat": 3}]
    assert sent[1].data["params"] == [[24000, 25000, 26000, 27000, 3]]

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
    status = hass.states.get("sensor.vacuum_scheduler_status")
    assert status.state == "countdown"
    # Away since leave(): the countdown already started then, out of the 10 minutes.
    started, ends = (dt_util.parse_datetime(status.attributes[k]) for k in ("countdown_from", "next_run"))
    assert started <= dt_util.utcnow() < ends
    assert ends - started == timedelta(minutes=10)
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


async def test_dock_is_tried_again_when_it_fails(hass, start, sent):
    calls = []

    async def _return(call):
        calls.append(call.service)
        if len(calls) == 1:
            raise HomeAssistantError("Error while calling APP_CHARGE")
        hass.states.async_set(VACUUM, "returning", hass.states.get(VACUUM).attributes)

    hass.services.async_register("vacuum", "stop", lambda call: None)
    hass.services.async_register("vacuum", "return_to_base", _return)
    await start([block("a", ["16"])])
    await leave(hass)
    await robot(hass, "cleaning")
    hass.states.async_set(HOME, "1")
    await robot(hass, "idle")
    await tick(0.1)
    assert calls == ["return_to_base", "return_to_base"]
    await tick(0.2)
    assert len(calls) == 2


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


async def set_paused(hass, room, paused):
    await hass.services.async_call(DOMAIN, "set_room_paused", {"room": room, "paused": paused}, blocking=True)


def days_ago(days):
    return (dt_util.now().date() - timedelta(days=days)).isoformat()


async def test_paused_room_is_left_out(hass, start, sent):
    async_mock_service(hass, "persistent_notification", "dismiss")
    entry = await start([block("a", ["16"]), block("b", ["16", "17"])])
    await set_paused(hass, "16", True)
    assert hass.states.get("sensor.vacuum_scheduler_rooms").attributes["paused"] == {"16": days_ago(0)}
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "run_block_now", {"profile": "normal", "block_id": "a"}, blocking=True
        )
    with pytest.raises(ServiceValidationError):
        await set_paused(hass, "99", True)
    await leave(hass)
    await clean(hass)
    assert segments(sent) == [[17]]
    # Nothing was cleaned in "a", so it still runs today if the room is turned on.
    assert set(run_state(hass, entry)["last_run"]) == {"b"}
    hass.states.async_set(HOME, "1")
    await set_paused(hass, "16", False)
    await leave(hass)
    await clean(hass)
    assert segments(sent) == [[17], [16]]


async def test_room_paused_during_the_pass(hass, start, sent):
    entry = await start([block("a", ["16", "17"], cycles=2)])
    await leave(hass)
    await robot(hass, "cleaning")
    await set_paused(hass, "16", True)
    await robot(hass, "returning", "docked")
    await tick(0.1)
    await clean(hass)
    # The room being cleaned is finished; the robot already has all its rounds.
    assert segments(sent) == [[16], [17]]
    assert run_state(hass, entry)["cleaned_rooms"] == ["16", "17"]


async def test_reminder_about_paused_room(hass, start):
    dismissed = async_mock_service(hass, "persistent_notification", "dismiss")
    pushed = async_mock_service(hass, "notify", "send_message")
    entry = await start(notify_entities=["notify.phone"])
    created = async_mock_service(hass, "persistent_notification", "create")
    store = hass.data[DOMAIN][entry.entry_id]["store"]
    await set_paused(hass, "16", True)

    for days, expected in ((2, 0), (3, 1), (4, 1)):
        store.data["paused"]["16"]["since"] = days_ago(days)
        await vs._remind_paused_rooms(hass, entry, store)
        await hass.async_block_till_done()
        assert (len(created), len(pushed)) == (expected, expected)
    assert "Kök" in pushed[0].data["message"] and "3 dagar" in pushed[0].data["message"]
    # Turning it off again when it already is doesn't restart the count.
    await set_paused(hass, "16", True)
    assert store.data["paused"]["16"]["since"] == days_ago(4)
    await set_paused(hass, "16", False)
    await hass.async_block_till_done()
    assert dismissed[0].data["notification_id"] == created[0].data["notification_id"]


async def test_reminder_runs_daily(hass, start):
    entry = await start()
    with patch.object(vs, "_remind_paused_rooms", AsyncMock()) as remind:
        at = dt_util.now().replace(hour=10, minute=0, second=0, microsecond=0) + timedelta(days=1)
        async_fire_time_changed(hass, at)
        await hass.async_block_till_done()
    remind.assert_awaited_once()
    assert entry.state.recoverable


async def test_phone_that_is_gone_does_not_stop_the_notice(hass, start):
    entry = await start(notify_entities=["notify.gone"])
    created = async_mock_service(hass, "persistent_notification", "create")
    await vs._send_notice(hass, entry, "x", "t", "m")
    await hass.async_block_till_done()
    assert len(created) == 1


async def test_first_is_cleaned_every_day_before_leftovers(hass, start, sent):
    rooms = [*ROOMS, {"segment_id": "18", "name": "Sovrum"}, {"segment_id": "19", "name": "Dörr"}]
    entry = await start(
        [{**block("a", ["16", "19"]), "first": ["19"]}, block("b", ["17", "18"])], rooms=rooms
    )
    state = run_state(hass, entry)
    state["last_clean"] = days_ago(1)
    state["last_run"] = {"a": days_ago(1)}
    state["progress"]["b"] = {"started": days_ago(1), "done": {"17": 1}}
    await leave(hass)
    for _ in range(4):
        await clean(hass)
    # The door, what was left in b, then today's a and b without what's already done.
    assert segments(sent) == [[19], [18], [16], [17]]
    assert state["last_run"] == {"a": days_ago(0), "b": days_ago(0)}

    hass.states.async_set(HOME, "1")
    await leave(hass)
    assert len(sent) == 4


async def test_first_then_continue_in_the_same_pass(hass, start, sent):
    zone = {**block("a", ["16", "17"]), "zones": ["z1"], "first": ["zone:z1"]}
    entry = await start([zone])
    await hass.services.async_call(DOMAIN, "set_zones", {"zones": [ZONE]}, blocking=True)
    await leave(hass)
    await clean(hass)
    await clean(hass)
    await interrupt(hass)
    assert [c.data["command"] for c in sent] == ["app_zoned_clean", "app_segment_clean", "app_segment_clean"]
    assert segments(sent)[1:] == [[16], [17]]
    status = hass.states.get("sensor.vacuum_scheduler_status")
    assert status.attributes["remaining"] == {"a": ["17"]}

    # The next day.
    run_state(hass, entry)["date"] = days_ago(1)
    run_state(hass, entry)["progress"]["a"]["started"] = days_ago(1)
    sent.clear()
    await leave(hass)
    await clean(hass)
    await clean(hass)
    assert sent[0].data["command"] == "app_zoned_clean"
    assert segments(sent)[1:] == [[17], [16]]


async def test_interrupted_first_job_is_not_counted(hass, start, sent):
    entry = await start([{**block("a", ["16", "17"]), "first": ["17"]}])
    await leave(hass)
    await interrupt(hass)
    assert run_state(hass, entry)["cleaned_rooms"] == []
    await leave(hass)
    await clean(hass)
    await clean(hass)
    assert segments(sent) == [[17], [17], [16]]


async def test_first_each_time_is_cleaned_every_time_everyone_leaves(hass, start, sent):
    entry = await start([{**block("a", ["16", "17"]), "first_each_time": ["17"]}])
    await leave(hass)
    await clean(hass)
    await clean(hass)
    assert segments(sent) == [[17], [16]]

    # Home again and away: only the room that's first every time, the pass is done.
    hass.states.async_set(HOME, "1")
    await hass.async_block_till_done()
    assert run_state(hass, entry)["away_cleaned"] == []
    await leave(hass)
    await clean(hass)
    assert segments(sent) == [[17], [16], [17]]

    # Still away, a retry doesn't do it again.
    await leave(hass)
    assert len(sent) == 3


async def test_first_once_a_day_is_not_redone_after_coming_home(hass, start, sent):
    await start([{**block("a", ["16", "17"]), "first": ["17"]}])
    await leave(hass)
    await clean(hass)
    await clean(hass)
    hass.states.async_set(HOME, "1")
    await hass.async_block_till_done()
    await leave(hass)
    assert segments(sent) == [[17], [16]]


async def test_interrupted_first_each_time_is_redone(hass, start, sent):
    entry = await start([{**block("a", ["16", "17"]), "first_each_time": ["17"]}])
    await leave(hass)
    await interrupt(hass)
    assert run_state(hass, entry)["away_cleaned"] == []
    await leave(hass)
    await clean(hass)
    await clean(hass)
    assert segments(sent) == [[17], [17], [16]]


async def test_manual_run_starts_with_first(hass, start, sent):
    await start([{**block("a", ["16", "17"]), "first": ["17"]}])
    await hass.services.async_call(
        DOMAIN, "run_block_now", {"profile": "normal", "block_id": "a"}, blocking=True
    )
    await tick()
    await clean(hass)
    await clean(hass)
    assert segments(sent) == [[17], [16]]


@pytest.mark.parametrize(
    ("idle_days", "settings", "expected"),
    [(2, {}, [17]), (3, {}, [16]), (3, {"restart_after": 7}, [17]), (30, {"restart_after": 0}, [17])],
)
async def test_starts_over_after_days_without_cleaning(hass, start, sent, idle_days, settings, expected):
    entry = await start([{**block("a", ["16", "17"]), **settings}])
    state = run_state(hass, entry)
    state["last_clean"] = days_ago(idle_days)
    state["progress"]["a"] = {"started": days_ago(40), "done": {"16": 1}}
    await leave(hass)
    assert segments(sent) == [expected]
    await robot(hass, "cleaning")
    assert state["last_clean"] == days_ago(0)


def done_notices(created):
    return [c for c in created if c.data["notification_id"].startswith("vacuum_scheduler_done_")]


async def test_notice_when_the_days_schedule_is_done_but_not_for_each_time_runs(hass, start, sent):
    created = async_mock_service(hass, "persistent_notification", "create")
    await start([{**block("a", ["16", "17"]), "first_each_time": ["17"]}])
    await leave(hass)
    await clean(hass)
    assert done_notices(created) == []
    await clean(hass)
    assert len(done_notices(created)) == 1

    # Leaving again later only cleans the room by the door, without a notice.
    hass.states.async_set(HOME, "1")
    await hass.async_block_till_done()
    await leave(hass)
    await clean(hass)
    assert segments(sent) == [[17], [16], [17]]
    assert len(done_notices(created)) == 1


async def test_no_done_notice_when_the_pass_is_interrupted(hass, start, sent):
    created = async_mock_service(hass, "persistent_notification", "create")
    await start([block("a", ["16", "17"])])
    await leave(hass)
    await clean(hass)
    await interrupt(hass)
    assert done_notices(created) == []


async def _phone_and_map(hass):
    """A phone from the companion app, and a robot with a map for each floor."""
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    ent_reg = er.async_get(hass)
    phone_entry = MockConfigEntry(domain="mobile_app", data={"device_name": "Test – Phone"})
    phone_entry.add_to_hass(hass)
    ent_reg.async_get_or_create(
        "notify", "mobile_app", "phone", config_entry=phone_entry, suggested_object_id="test_phone"
    )
    robot_entry = MockConfigEntry(domain="roborock")
    robot_entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=robot_entry.entry_id, identifiers={("roborock", "r1")}
    )
    # The id is taken while the robot has a state.
    robot_state = hass.states.get(VACUUM)
    hass.states.async_remove(VACUUM)
    ent_reg.async_get_or_create(
        "vacuum", "roborock", "r1", device_id=device.id, suggested_object_id="robot"
    )
    hass.states.async_set(VACUUM, robot_state.state, robot_state.attributes)
    for floor in ("Upstairs", "Downstairs"):
        entity = ent_reg.async_get_or_create(
            "image", "roborock", floor, device_id=device.id, original_name=f"{floor} ", suggested_object_id=floor
        )
        hass.states.async_set(entity.entity_id, "x", {"entity_picture": f"/api/image_proxy/{entity.entity_id}?token=t"})
    return async_mock_service(hass, "notify", "mobile_app_test_phone")


async def test_no_countdown_while_home_assistant_starts(hass, start, sent):
    """A zone counts nobody until the people are loaded: that isn't an empty house."""
    from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
    from homeassistant.core import CoreState

    hass.set_state(CoreState.starting)
    _start = start
    # The fixture says someone is home; at a real start the zone says 0 at first.
    original = hass.states.async_set

    async def start_with_empty_zone(*args, **kwargs):
        original(HOME, "0")
        return await _start(*args, **kwargs)

    await start_with_empty_zone([block("a", ["16"])])
    status = lambda: hass.states.get("sensor.vacuum_scheduler_status").state
    assert status() == "waiting"
    hass.states.async_set(HOME, "1")
    await hass.async_block_till_done()
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()
    assert status() == "waiting"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=11))
    await hass.async_block_till_done()
    assert len(sent) == 0


async def test_away_when_home_assistant_has_started_counts_down(hass, start):
    from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
    from homeassistant.core import CoreState

    hass.set_state(CoreState.starting)
    await start([block("a", ["16"])])
    hass.states.async_set(HOME, "0")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.vacuum_scheduler_status").state == "waiting"
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.vacuum_scheduler_status").state == "countdown"


async def test_status_says_when_the_house_is_empty(hass, start):
    await start()
    empty = lambda: hass.states.get("sensor.vacuum_scheduler_status").attributes["house_empty"]
    assert empty() is False
    await leave(hass)
    assert empty() is True
    hass.states.async_set(HOME, "1")
    await hass.async_block_till_done()
    assert empty() is False


async def test_status_finds_the_map_once_the_robot_has_loaded(hass, start):
    await _phone_and_map(hass)
    await start()
    attributes = lambda: hass.states.get("sensor.vacuum_scheduler_status").attributes
    assert attributes()["map_entity"] is None
    with patch.object(vs, "get_current_map_name", return_value="Downstairs"):
        hass.states.async_set(VACUUM, "cleaning")
        await hass.async_block_till_done()
        assert attributes()["map_entity"] == "image.downstairs"


async def test_notice_on_the_phone_shows_the_map_of_the_floor(hass, start):
    pushed = await _phone_and_map(hass)
    entry = await start(notify_entities=["notify.test_phone"])
    with patch.object(vs, "get_current_map_name", return_value="Downstairs"):
        await vs._send_notice(hass, entry, "id", "Titel", "Text")
    assert pushed[0].data["data"] == {"image": "/api/image_proxy/image.downstairs?token=t"}
    assert pushed[0].data["message"] == "Text"


async def test_notice_image_can_be_your_own_or_none(hass, start):
    pushed = await _phone_and_map(hass)
    sent = async_mock_service(hass, "notify", "send_message")
    entry = await start(notify_entities=["notify.test_phone"], notice_image="/local/robot.jpg")
    await vs._send_notice(hass, entry, "id", "Titel", "Text")
    assert pushed[0].data["data"] == {"image": "/local/robot.jpg"}

    hass.config_entries.async_update_entry(entry, options={**entry.data, "notice_image": "none"})
    await hass.async_block_till_done()
    await vs._send_notice(hass, entry, "id", "Titel", "Text")
    assert len(pushed) == 1
    assert sent[0].data["entity_id"] == "notify.test_phone"
