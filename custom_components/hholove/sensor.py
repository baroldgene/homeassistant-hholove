"""Visit and cleaning sensors for HHOLOVE litter boxes."""

from datetime import datetime

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import HholoveConfigEntry
from .entity import HholoveEntity, async_add_device_entities
from .tuya import TuyaConfigEntry, TuyaCoordinator
from .tuya_entities import sensors

_XIAOYI_PRODUCT_ID = "uksandhg0oisxein"
# Values for data point 108 from the Android app's XIAOYI profile.
_STATUS_BY_DP_VALUE = {
    "satnd_by": "idle",
    "clump": "clumping",
    "clean": "cleaning",
    "empty": "emptying",
    "sleep": "sleep",
    "cat_inside": "cat_inside",
}
_STATUS_OPTIONS = list(_STATUS_BY_DP_VALUE.values())


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HholoveConfigEntry | TuyaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up activity and status sensors for each device."""
    if isinstance(entry.runtime_data, TuyaCoordinator):
        async_add_entities(sensors(entry.runtime_data))
        return
    async_add_device_entities(
        entry, async_add_entities, DailyVisitCountSensor, "daily_visit_count"
    )
    async_add_device_entities(
        entry, async_add_entities, LastCleanedSensor, "last_cleaned"
    )
    async_add_device_entities(entry, async_add_entities, StatusSensor, "status")


class DailyVisitCountSensor(HholoveEntity, SensorEntity):
    """The cloud-reported daily count in Home Assistant's time zone."""

    _attr_name = "Daily visit count"

    @property
    def native_value(self) -> int | None:
        """Return today's visit count."""
        return self.device_data.visits


class StatusSensor(HholoveEntity, SensorEntity):
    """Current operating state from an authorized Tuya device."""

    _attr_name = "Status"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = _STATUS_OPTIONS

    async def async_added_to_hass(self) -> None:
        """Listen for updates from Home Assistant's Tuya integration."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                f"tuya_entry_update_{self._device_id}",
                self._async_tuya_update,
            )
        )

    @callback
    def _async_tuya_update(self, *_args: object) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> str | None:
        """Return the matching box's reported operating state, if available."""
        # shortcut: uses Tuya's entry runtime data, switch when a public DP API exists.
        for entry in self.hass.config_entries.async_loaded_entries("tuya"):
            if (
                manager := getattr(
                    getattr(entry, "runtime_data", None), "manager", None
                )
            ) is None:
                continue
            device = manager.device_map.get(self._device_id)
            if (
                device is not None
                and device.product_id == _XIAOYI_PRODUCT_ID
                and device.online
                and device.set_up
            ):
                value = device.status.get("state")
                return (
                    _STATUS_BY_DP_VALUE.get(value) if isinstance(value, str) else None
                )
        return None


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
