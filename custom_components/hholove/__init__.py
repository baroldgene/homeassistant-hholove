"""HHOLOVE local litter box integration."""

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import (
    ConfigEntryError,
    ConfigEntryNotReady,
    HomeAssistantError,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr

from .const import CONF_TUYA_ENTRY, DOMAIN
from .tuya import TuyaConfigEntry, TuyaCoordinator

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS = (
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SWITCH,
    Platform.NUMBER,
    Platform.TIME,
    Platform.EVENT,
)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register the explicitly confirmed maintenance action."""

    async def factory_reset(call: ServiceCall) -> None:
        for entry in hass.config_entries.async_loaded_entries(DOMAIN):
            coordinator = entry.runtime_data
            if coordinator.device.id == call.data[CONF_DEVICE_ID]:
                await coordinator.press("reset", True)
                return
        raise HomeAssistantError("Select an L1 connected through HHOLOVE")

    hass.services.async_register(
        DOMAIN,
        "factory_reset",
        factory_reset,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): cv.string,
                vol.Required("confirm"): vol.All(cv.boolean, vol.In([True])),
            }
        ),
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: TuyaConfigEntry) -> bool:
    """Set up the local connection and its entities."""
    if CONF_TUYA_ENTRY not in entry.data:
        raise ConfigEntryError(
            "Set up your litter box in Tuya Smart and add HHOLOVE again"
        )

    registry = dr.async_get(hass)
    tuya_identifier = ("tuya", entry.data[CONF_DEVICE_ID])
    tuya_device = registry.async_get_device_by_identifier(
        tuya_identifier, entry.data[CONF_TUYA_ENTRY]
    )
    if tuya_device is None:
        raise ConfigEntryNotReady("The existing Tuya litter box is unavailable")

    coordinator = TuyaCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    # Home Assistant links devices in different config entries by shared identifiers.
    coordinator.device = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={tuya_identifier},
        manufacturer="HHOLOVE",
        model="Open-Top L1",
        name=entry.title,
    )
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.start(entry)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TuyaConfigEntry) -> bool:
    """Unload the entities and close the local connection."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.stop()
    return True
