"""Poll the HHOLOVE cloud on one schedule per account."""

import logging
from dataclasses import replace
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from aiohttp import DummyCookieJar
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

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
            async_create_clientsession(hass, cookie_jar=DummyCookieJar()),
            self._async_login,
        )
        self._checked_history_days: dict[str, date] = {}

    async def _async_setup(self) -> None:
        try:
            await self._async_login(self.hass.config.time_zone)
        except HholoveAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from None
        except HholoveError as err:
            raise ConfigEntryNotReady(str(err)) from None

    async def _async_login(self, timezone: str) -> None:
        account_id = await self._client.async_login(
            self.config_entry.data[CONF_EMAIL],
            self.config_entry.data[CONF_PASSWORD],
            timezone,
        )
        if account_id != self.config_entry.unique_id:
            raise HholoveAuthError("The login returned a different HHOLOVE account")

    async def _async_update_data(self) -> dict[str, LitterBoxData]:
        timezone = ZoneInfo(self.hass.config.time_zone)
        today = dt_util.now(timezone).date()
        try:
            devices = await self._client.async_today(timezone.key)
            for device_id, box in devices.items():
                devices[device_id] = await self._async_update_cleaning(
                    device_id, box, today, timezone
                )
        except HholoveAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from None
        except HholoveError as err:
            raise UpdateFailed(str(err)) from None
        return devices

    async def _async_update_cleaning(
        self, device_id: str, box: LitterBoxData, today: date, timezone: ZoneInfo
    ) -> LitterBoxData:
        if (uuid := box.uuid) is None:
            return box
        try:
            last_cleaned = await self._client.async_last_cleaned(uuid, today, timezone)
        except HholoveAuthError:
            raise
        except HholoveError as err:
            _LOGGER.debug("Could not update HHOLOVE cleaning history: %s", err)
            return box

        # Catch a finish near midnight before it falls out of today's history.
        if last_cleaned is not None:
            self._checked_history_days[device_id] = today
        elif self._checked_history_days.get(device_id) != today:
            try:
                last_cleaned = await self._client.async_last_cleaned(
                    uuid, today - timedelta(days=1), timezone
                )
            except HholoveAuthError:
                raise
            except HholoveError as err:
                _LOGGER.debug(
                    "Could not read yesterday's HHOLOVE cleaning history: %s", err
                )
            else:
                self._checked_history_days[device_id] = today
        return replace(box, last_cleaned=last_cleaned, history_available=True)
