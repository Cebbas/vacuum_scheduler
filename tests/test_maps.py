"""Reading maps out of the Roborock integration's memory."""
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest
from homeassistant.helpers.entity_component import DATA_INSTANCES
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.vacuum_scheduler as vs
from custom_components.vacuum_scheduler.const import DOMAIN
from custom_components.vacuum_scheduler.maps import get_current_map, get_maps

from .test_engine import DATA, VACUUM

CALIBRATION = [{"vacuum": {"x": 0, "y": 0}, "map": {"x": 0, "y": 0}}] * 3


def content(calibration=CALIBRATION):
    return NS(
        image_content=b"png",
        map_data=NS(
            calibration=lambda: calibration,
            image=NS(dimensions=NS(width=100, height=50, scale=4)),
            rooms={16: NS(x0=1, y0=2, x1=3, y1=4)},
        ),
    )


def install(hass, properties):
    entity = NS(coordinator=NS(properties_api=properties))
    hass.data[DATA_INSTANCES] = {"vacuum": NS(get_entity=lambda _id: entity)}


@pytest.fixture
def roborock(hass):
    room = NS(segment_id=16, name="Kök")
    install(
        hass,
        NS(
            maps=NS(current_map=0),
            home=NS(
                home_map_info={
                    0: NS(name="Nere ", rooms=[room]),
                    1: NS(name="", rooms=[room]),
                    2: NS(name="Tom", rooms=[]),
                    3: NS(name="Okalibrerad", rooms=[room]),
                },
                home_map_content={0: content(), 1: content(), 2: content(), 3: content(None)},
            ),
        ),
    )


def test_maps(hass, roborock):
    maps = get_maps(hass, VACUUM)
    assert [(m["flag"], m["name"], m["current"]) for m in maps] == [(0, "Nere", True), (1, "Karta 1", False)]
    assert (maps[0]["width"], maps[0]["height"], maps[0]["image"]) == (400, 200, "cG5n")
    assert maps[0]["rooms"] == [{"name": "Kök", "box": [1, 2, 3, 4]}]
    assert get_current_map(hass, VACUUM) == 0


def test_other_vacuums_have_no_maps(hass):
    assert get_maps(hass, VACUUM) == []
    assert get_current_map(hass, VACUUM) is None
    install(hass, NS())
    assert get_maps(hass, VACUUM) == []
    assert get_current_map(hass, VACUUM) is None


async def test_websocket_command(hass, enable_custom_integrations, hass_ws_client):
    assert await async_setup_component(hass, "websocket_api", {})
    hass.config.components.update({"frontend", "http", "panel_custom"})
    entry = MockConfigEntry(domain=DOMAIN, data=DATA)
    entry.add_to_hass(hass)
    with patch.object(vs, "_async_register_frontend"), patch.object(vs, "get_maps", return_value=[{"flag": 0}]):
        assert await hass.config_entries.async_setup(entry.entry_id)
        client = await hass_ws_client(hass)
        await client.send_json_auto_id({"type": "vacuum_scheduler/maps"})
        assert (await client.receive_json())["result"] == {"maps": [{"flag": 0}]}
