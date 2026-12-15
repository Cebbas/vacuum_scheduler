"""Maps from the Roborock integration, for drawing zones in the panel.

Home Assistant only exposes the map as an image, without the calibration needed to
turn a point in it into robot coordinates. The Roborock integration has both in
memory, so they're read from there. That isn't a public API: everything here gives
up quietly if it looks different, and the panel falls back to entering corners.
"""
from __future__ import annotations

import base64
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_component import DATA_INSTANCES

_LOGGER = logging.getLogger(__name__)


def _properties(hass: HomeAssistant, vacuum_entity: str) -> Any:
    component = hass.data.get(DATA_INSTANCES, {}).get("vacuum")
    entity = component.get_entity(vacuum_entity) if component else None
    return entity.coordinator.properties_api


def get_current_map(hass: HomeAssistant, vacuum_entity: str) -> int | None:
    """The map (floor) the robot is using, or None if unknown."""
    try:
        return _properties(hass, vacuum_entity).maps.current_map
    except AttributeError:
        return None


def get_current_map_name(hass: HomeAssistant, vacuum_entity: str) -> str | None:
    """The name of the map (floor) the robot is using, or None if unknown."""
    try:
        properties = _properties(hass, vacuum_entity)
        info = (properties.home.home_map_info or {}).get(properties.maps.current_map)
        return (info.name or "").strip() or None
    except AttributeError:
        return None


def get_maps(hass: HomeAssistant, vacuum_entity: str) -> list[dict[str, Any]]:
    """All maps that have rooms, each with its image and calibration."""
    maps = []
    try:
        home = _properties(hass, vacuum_entity).home
        for flag, info in (home.home_map_info or {}).items():
            content = (home.home_map_content or {}).get(flag)
            if content is None or not content.image_content or not info.rooms:
                continue
            data = content.map_data
            if data is None or not (calibration := data.calibration()):
                continue
            names = {room.segment_id: room.name for room in info.rooms}
            size = data.image.dimensions
            maps.append(
                {
                    "flag": flag,
                    "name": (info.name or "").strip() or f"Karta {flag}",
                    "current": flag == get_current_map(hass, vacuum_entity),
                    # Sent together with the calibration, since both change when the map grows.
                    "image": base64.b64encode(content.image_content).decode(),
                    "width": int(size.width * size.scale),
                    "height": int(size.height * size.scale),
                    "calibration": calibration,
                    "rooms": [
                        {"name": names.get(number), "box": [room.x0, room.y0, room.x1, room.y1]}
                        for number, room in (data.rooms or {}).items()
                    ],
                }
            )
    except (AttributeError, TypeError) as err:
        _LOGGER.debug("Vacuum Scheduler: no maps available for %s: %s", vacuum_entity, err)
    return maps
