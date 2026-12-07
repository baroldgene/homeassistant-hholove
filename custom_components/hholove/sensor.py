"""Activity and status sensors for the L1."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .tuya import TuyaConfigEntry
from .tuya_entities import sensors


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TuyaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up activity and status sensors."""
    async_add_entities(sensors(entry.runtime_data))
