"""Configure and reauthenticate a global HHOLOVE account."""

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from aiohttp import DummyCookieJar
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import HholoveAuthError, HholoveClient, HholoveError
from .const import DOMAIN

_CREDENTIALS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): TextSelector(
            TextSelectorConfig(type=TextSelectorType.EMAIL)
        ),
        vol.Required(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
    }
)


class HholoveConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up an account using its email address and password."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Validate a new account."""
        return await self._async_step_credentials("user", user_input)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauthentication for an existing account."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Validate replacement credentials."""
        return await self._async_step_credentials("reauth_confirm", user_input)

    async def _async_step_credentials(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            password = user_input[CONF_PASSWORD]
            session = async_create_clientsession(
                self.hass, auto_cleanup=False, cookie_jar=DummyCookieJar()
            )
            client = HholoveClient(session)
            try:
                account_id = await client.async_login(
                    email, password, self.hass.config.time_zone
                )
            except HholoveAuthError:
                errors["base"] = "invalid_auth"
            except HholoveError:
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(account_id)
                credentials = {CONF_EMAIL: email, CONF_PASSWORD: password}
                if step_id == "reauth_confirm":
                    self._abort_if_unique_id_mismatch()
                    return self.async_update_reload_and_abort(
                        self._get_reauth_entry(), data_updates=credentials
                    )
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title="HHOLOVE", data=credentials)
            finally:
                session.detach()

        return self.async_show_form(
            step_id=step_id, data_schema=_CREDENTIALS_SCHEMA, errors=errors
        )
