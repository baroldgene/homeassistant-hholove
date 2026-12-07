"""Daily visit count sensors for HHOLOVE litter boxes."""

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import HholoveConfigEntry
from .entity import HholoveEntity, async_add_device_entities


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HholoveConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the daily visit count for each device."""
    async_add_device_entities(
        entry, async_add_entities, DailyVisitCountSensor, "daily_visit_count"
    )


class DailyVisitCountSensor(HholoveEntity, SensorEntity):
    """The cloud-reported daily count in Home Assistant's time zone."""

    _attr_name = "Daily visit count"

    @property
    def native_value(self) -> int | None:
        """Return today's visit count."""
        return self.device_data.visits
