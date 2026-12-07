"""Native controls for a Tuya Smart-paired L1."""

from homeassistant.components.button import ButtonEntity
from homeassistant.exceptions import HomeAssistantError

from .tuya_entities import L1Button, L1Entity


class L1RefreshButton(L1Entity, ButtonEntity):
    """Request a fresh snapshot even when the last read failed."""

    _attr_icon = "mdi:refresh"

    @property
    def available(self) -> bool:
        return True

    async def async_press(self) -> None:
        await self.coordinator.async_refresh()
        if not self.coordinator.last_update_success:
            raise HomeAssistantError("Could not refresh data from the litter box")


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities(
        (
            L1Button(entry.runtime_data, "clean", "Clean"),
            L1Button(entry.runtime_data, "empty", "Empty"),
            L1RefreshButton(entry.runtime_data, "refresh_data", "Refresh data"),
        )
    )
