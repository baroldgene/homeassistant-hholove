"""Native controls for a Tuya Smart-paired L1."""

from .tuya_entities import L1Button


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities(
        (
            L1Button(entry.runtime_data, "clean", "Clean"),
            L1Button(entry.runtime_data, "empty", "Empty"),
        )
    )
