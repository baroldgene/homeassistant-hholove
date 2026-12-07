"""HHOLOVE cloud polling integration."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import HholoveConfigEntry, HholoveCoordinator

PLATFORMS = (Platform.SENSOR, Platform.BINARY_SENSOR)


async def async_setup_entry(hass: HomeAssistant, entry: HholoveConfigEntry) -> bool:
    """Set up one account and its entities."""
    coordinator = HholoveCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HholoveConfigEntry) -> bool:
    """Unload the account's entities."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
