"""Shared device registration for HHOLOVE entities."""

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import LitterBoxData
from .const import DOMAIN
from .coordinator import HholoveConfigEntry, HholoveCoordinator

_UNKNOWN_DEVICE = LitterBoxData(visits=None, online=None)


class HholoveEntity(CoordinatorEntity[HholoveCoordinator]):
    """An entity for a device identified by its cloud device ID."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: HholoveCoordinator, device_id: str, key: str
    ) -> None:
        """Associate the entity with its device."""
        super().__init__(coordinator)
        self._device_id = device_id
        self._attr_unique_id = f"{device_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_id)},
            manufacturer="HHOLOVE",
            name="HHOLOVE litter box",
        )

    @property
    def device_data(self) -> LitterBoxData:
        """Return unknown values if the device is absent from this feed."""
        return self.coordinator.data.get(self._device_id, _UNKNOWN_DEVICE)


@callback
def async_add_device_entities(
    entry: HholoveConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    entity_type: type[HholoveEntity],
    key: str,
) -> None:
    """Add entities for current devices and for devices seen on later polls."""
    coordinator = entry.runtime_data
    known_devices: set[str] = set()

    @callback
    def async_add_new_devices() -> None:
        new_devices = coordinator.data.keys() - known_devices
        if new_devices:
            known_devices.update(new_devices)
            async_add_entities(
                entity_type(coordinator, device_id, key) for device_id in new_devices
            )

    async_add_new_devices()
    entry.async_on_unload(coordinator.async_add_listener(async_add_new_devices))
