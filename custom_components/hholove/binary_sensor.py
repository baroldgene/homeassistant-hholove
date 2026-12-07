"""Cloud connectivity sensors for HHOLOVE litter boxes."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import HholoveConfigEntry
from .entity import HholoveEntity, async_add_device_entities
from .tuya import TuyaConfigEntry, TuyaCoordinator
from .tuya_entities import binary_sensors


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HholoveConfigEntry | TuyaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up cloud connectivity for each device."""
    if isinstance(entry.runtime_data, TuyaCoordinator):
        async_add_entities(binary_sensors(entry.runtime_data))
        return
    async_add_device_entities(
        entry, async_add_entities, CloudConnectivitySensor, "cloud_connectivity"
    )


class CloudConnectivitySensor(HholoveEntity, BinarySensorEntity):
    """The last connectivity state reported in a successful feed update."""

    _attr_name = "Cloud connectivity"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    @property
    def is_on(self) -> bool | None:
        """Return the cloud's online or offline state, if known."""
        return self.device_data.online
