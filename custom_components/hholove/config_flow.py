"""Configure and reauthenticate a global HHOLOVE account."""

from collections.abc import Mapping
from datetime import timedelta
from typing import Any

import voluptuous as vol
from aiohttp import DummyCookieJar
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_DEVICE_ID, CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.util import dt as dt_util

from .api import HholoveAuthError, HholoveClient, HholoveError
from .const import (
    CONF_HIDE_LEGACY,
    CONF_PROJECT_ID,
    CONF_PROJECT_REGION,
    CONF_PROJECT_SECRET,
    CONF_TUYA_ENTRY,
    CONF_TUYA_KEY,
    DOMAIN,
)
from .tuya import TuyaCoordinator, build_clients, l1_devices
from .tuya_api import REGIONS, TuyaAuthError, TuyaError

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
        if user_input is None and l1_devices(self.hass):
            return self.async_show_menu(
                step_id="user", menu_options=["tuya", "hholove_cloud"]
            )
        return await self._async_step_credentials("user", user_input)

    async def async_step_hholove_cloud(self, user_input=None) -> ConfigFlowResult:
        return await self._async_step_credentials("hholove_cloud", user_input)

    async def async_step_tuya(self, user_input=None) -> ConfigFlowResult:
        return await self._async_step_tuya("tuya", user_input)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauthentication for an existing account."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Validate replacement credentials."""
        entry = self._get_reauth_entry()
        if CONF_TUYA_KEY in entry.data:
            return await self._async_step_tuya("tuya_reauth", user_input, entry)
        return await self._async_step_credentials("reauth_confirm", user_input)

    async def async_step_tuya_reauth(self, user_input=None) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm(user_input)

    async def async_step_reconfigure(self, user_input=None) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        if CONF_TUYA_KEY not in entry.data:
            return self.async_abort(reason="reauth_required")
        return await self._async_step_tuya("reconfigure", user_input, entry)

    async def _async_step_tuya(
        self,
        step_id: str,
        user_input: dict[str, Any] | None,
        entry: ConfigEntry | None = None,
    ) -> ConfigFlowResult:
        devices = l1_devices(self.hass) if entry is None else {}
        if entry is None and not devices:
            return self.async_abort(reason="no_tuya_device")

        errors = {}
        if user_input is not None:
            if entry is None:
                if (target := devices.get(user_input[CONF_DEVICE_ID])) is None:
                    return self.async_abort(reason="no_tuya_device")
                tuya_entry_id, device_id, name = target
            else:
                tuya_entry_id = entry.data[CONF_TUYA_ENTRY]
                device_id = entry.data[CONF_DEVICE_ID]
                name = entry.title

            key = user_input.get(CONF_TUYA_KEY, "").strip().removeprefix("Bearer ")
            if not key and entry is not None and step_id == "reconfigure":
                key = entry.data[CONF_TUYA_KEY]
            data = {
                CONF_TUYA_KEY: key,
                CONF_DEVICE_ID: device_id,
                CONF_TUYA_ENTRY: tuya_entry_id,
                CONF_HIDE_LEGACY: user_input.get(CONF_HIDE_LEGACY, False),
            }
            project_id = user_input.get(CONF_PROJECT_ID, "").strip()
            project_secret = user_input.get(CONF_PROJECT_SECRET, "").strip()
            region = user_input.get(CONF_PROJECT_REGION)
            if (
                entry is not None
                and project_id == entry.data.get(CONF_PROJECT_ID)
                and not project_secret
            ):
                project_secret = entry.data.get(CONF_PROJECT_SECRET, "")
            if bool(project_id) != bool(project_secret):
                errors["base"] = "project_credentials"
            else:
                if project_id:
                    data.update(
                        {
                            CONF_PROJECT_ID: project_id,
                            CONF_PROJECT_SECRET: project_secret,
                        }
                    )
                    if region:
                        data[CONF_PROJECT_REGION] = region
                try:
                    smart, project = build_clients(self.hass, data)
                    await smart.snapshot()
                except TuyaAuthError:
                    errors["base"] = "invalid_tuya_key"
                except TuyaError:
                    errors["base"] = "cannot_connect_tuya"
                else:
                    if project is not None:
                        now = dt_util.utcnow()
                        try:
                            await project.reports(
                                TuyaCoordinator.timestamp(now - timedelta(minutes=10)),
                                TuyaCoordinator.timestamp(now),
                            )
                        except TuyaError:
                            errors["base"] = "cannot_read_project"
                    if not errors:
                        await self.async_set_unique_id(f"tuya:{device_id}")
                        if entry is not None:
                            self._abort_if_unique_id_mismatch()
                            return self.async_update_reload_and_abort(entry, data=data)
                        self._abort_if_unique_id_configured()
                        return self.async_create_entry(title=name, data=data)

        password = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
        fields = {}
        if devices:
            fields[vol.Required(CONF_DEVICE_ID)] = SelectSelector(
                SelectSelectorConfig(
                    options=[
                        {"value": registry_id, "label": values[2]}
                        for registry_id, values in devices.items()
                    ]
                )
            )
        key_marker = vol.Optional if step_id == "reconfigure" else vol.Required
        fields[key_marker(CONF_TUYA_KEY)] = password
        values = entry.data if entry else {}
        fields[
            vol.Optional(CONF_PROJECT_ID, default=values.get(CONF_PROJECT_ID, ""))
        ] = str
        fields[vol.Optional(CONF_PROJECT_SECRET)] = password
        fields[vol.Optional(CONF_PROJECT_REGION)] = SelectSelector(
            SelectSelectorConfig(options=list(REGIONS))
        )
        fields[
            vol.Optional(CONF_HIDE_LEGACY, default=values.get(CONF_HIDE_LEGACY, False))
        ] = bool
        schema = (
            self.add_suggested_values_to_schema(
                vol.Schema(fields), {CONF_PROJECT_REGION: values[CONF_PROJECT_REGION]}
            )
            if CONF_PROJECT_REGION in values
            else vol.Schema(fields)
        )
        return self.async_show_form(step_id=step_id, data_schema=schema, errors=errors)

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
