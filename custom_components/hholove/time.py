"""Time settings for the L1."""

from .tuya_entities import TIMES, L1Time


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities(
        L1Time(entry.runtime_data, key, name) for key, name in TIMES.items()
    )
