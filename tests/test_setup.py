"""Config flow, and panel registration against the real http component."""
from unittest.mock import patch

from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.vacuum_scheduler as vs
from custom_components.vacuum_scheduler.const import DOMAIN

from .test_engine import DATA, MOP


async def test_card_url_is_versioned_and_survives_reload(hass, enable_custom_integrations, hass_client):
    assert await async_setup_component(hass, "http", {})
    hass.config.components.update({"frontend", "panel_custom"})
    entry = MockConfigEntry(domain=DOMAIN, data=DATA)
    entry.add_to_hass(hass)
    with (
        patch.object(vs, "async_register_panel") as panel,
        patch.object(vs, "add_extra_js_url"),
        patch.object(vs, "async_remove_panel"),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        assert await hass.config_entries.async_reload(entry.entry_id)
        url = panel.call_args.kwargs["module_url"]
        assert "?v=" in url and not url.endswith("None")
        client = await hass_client()
        assert (await client.get(url)).status == 200
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_options_flow_can_clear_optional_entities(hass, enable_custom_integrations):
    hass.config.components.update({"frontend", "http", "panel_custom"})
    entry = MockConfigEntry(domain=DOMAIN, data={**DATA, "mop_intensity_entity": MOP})
    entry.add_to_hass(hass)
    with patch.object(vs, "async_setup_entry", return_value=True):
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        flow = await hass.config_entries.options.async_configure(
            flow["flow_id"],
            {"vacuum_entity": "vacuum.robot", "presence_entity": "zone.home", "semester_interval_days": 3},
        )
        await hass.config_entries.options.async_configure(flow["flow_id"], {"rooms_raw": "16,Kök"})
    assert vs._entry_value(entry, "profile_entity") is None
    assert vs._entry_value(entry, "mop_intensity_entity") is None
    assert vs._entry_value(entry, "semester_interval_days") == 3
