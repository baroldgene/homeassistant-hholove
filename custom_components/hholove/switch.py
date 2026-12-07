"""Switches for L1 configuration."""

from .tuya_entities import SWITCHES, L1Switch


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities(
        L1Switch(entry.runtime_data, key, name) for key, name in SWITCHES.items()
    )
