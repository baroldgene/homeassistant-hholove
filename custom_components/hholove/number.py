"""Numeric L1 configuration."""

from homeassistant.const import UnitOfTime

from .tuya_entities import L1Number


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities(
        (
            L1Number(
                entry.runtime_data,
                "clumping_duration",
                "Clumping delay",
                60,
                UnitOfTime.MINUTES,
            ),
            L1Number(
                entry.runtime_data,
                "reminder_cycle",
                "Reminder interval",
                31,
                UnitOfTime.DAYS,
            ),
        )
    )
