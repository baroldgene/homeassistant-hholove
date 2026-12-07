"""Local connectivity and alarms for the L1."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .tuya import TuyaConfigEntry
from .tuya_entities import binary_sensors


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TuyaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up local connectivity and alarm sensors."""
    async_add_entities(binary_sensors(entry.runtime_data))
