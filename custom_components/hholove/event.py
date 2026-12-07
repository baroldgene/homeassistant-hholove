"""Activity events for the L1."""

from .tuya_entities import L1ActivityEvent


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        (
            L1ActivityEvent(
                coordinator, "cat_toileting_record", "Visit events", ["visit"]
            ),
            L1ActivityEvent(
                coordinator,
                "completion_of_cleaning",
                "Cleaning events",
                ["automatic", "manual", "empty"],
            ),
        )
    )
