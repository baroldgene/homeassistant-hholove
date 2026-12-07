"""Poll the HHOLOVE cloud once per account."""

import logging
from datetime import timedelta

from aiohttp import DummyCookieJar
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import HholoveAuthError, HholoveClient, HholoveError, LitterBoxData
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

type HholoveConfigEntry = ConfigEntry[HholoveCoordinator]


class HholoveCoordinator(DataUpdateCoordinator[dict[str, LitterBoxData]]):
    """Share the daily activity feed across all of an account's devices."""

    config_entry: HholoveConfigEntry

    def __init__(self, hass: HomeAssistant, entry: HholoveConfigEntry) -> None:
        """Reuse a cookie-free HTTP session across polls."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=10),
        )
        self._client = HholoveClient(
            async_create_clientsession(hass, cookie_jar=DummyCookieJar())
        )

    async def _async_setup(self) -> None:
        try:
            account_id = await self._client.async_login(
                self.config_entry.data[CONF_EMAIL],
                self.config_entry.data[CONF_PASSWORD],
                self.hass.config.time_zone,
            )
        except HholoveAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from None
        except HholoveError as err:
            raise ConfigEntryNotReady(str(err)) from None
        if account_id != self.config_entry.unique_id:
            raise ConfigEntryAuthFailed(
                "The login returned a different HHOLOVE account"
            )

    async def _async_update_data(self) -> dict[str, LitterBoxData]:
        try:
            return await self._client.async_today(self.hass.config.time_zone)
        except HholoveAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from None
        except HholoveError as err:
            raise UpdateFailed(str(err)) from None
