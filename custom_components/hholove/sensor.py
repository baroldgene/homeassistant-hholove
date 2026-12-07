"""Visit and cleaning sensors for HHOLOVE litter boxes."""

from datetime import datetime

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
)
from homeassistant.core import HomeAssistant, callback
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
    async_add_device_entities(
        entry, async_add_entities, LastCleanedSensor, "last_cleaned"
    )


class DailyVisitCountSensor(HholoveEntity, SensorEntity):
    """The cloud-reported daily count in Home Assistant's time zone."""

    _attr_name = "Daily visit count"

    @property
    def native_value(self) -> int | None:
        """Return today's visit count."""
        return self.device_data.visits


class LastCleanedSensor(HholoveEntity, RestoreSensor):
    """The latest completed cleaning reported in the activity history."""

    _attr_name = "Last cleaned"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_native_value: datetime | None = None

    @property
    def available(self) -> bool:
        """Require a successful day history read for this device."""
        return super().available and self.device_data.history_available

    async def async_added_to_hass(self) -> None:
        """Restore the last known finish across restarts."""
        await super().async_added_to_hass()
        if (
            (stored := await self.async_get_last_sensor_data())
            and isinstance(stored.native_value, datetime)
            and stored.native_value.tzinfo is not None
        ):
            self._attr_native_value = stored.native_value
        self._record_latest_cleaning()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._record_latest_cleaning()
        super()._handle_coordinator_update()

    @callback
    def _record_latest_cleaning(self) -> None:
        completed = self.device_data.last_cleaned
        if completed is not None and (
            self._attr_native_value is None or completed > self._attr_native_value
        ):
            self._attr_native_value = completed
