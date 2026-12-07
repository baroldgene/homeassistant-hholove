"""Configure and reauthenticate a global HHOLOVE account."""

from collections.abc import Mapping
from datetime import timedelta
from typing import Any

import voluptuous as vol
from aiohttp import DummyCookieJar
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
)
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
    CONF_LOCAL_HOST,
    CONF_PROJECT_ID,
    CONF_PROJECT_REGION,
    CONF_PROJECT_SECRET,
    CONF_TUYA_ENTRY,
    CONF_TUYA_KEY,
    CONF_TUYA_TRANSPORT,
    DOMAIN,
    LOCAL,
    SMART_CONTROL,
)
from .tuya import TuyaCoordinator, build_clients, l1_devices, project_region
from .tuya_api import REGIONS, TuyaAuthError, TuyaError
from .tuya_lan import (
    LocalConnectionError,
    LocalControl,
    LocalKeyUnavailable,
    private_address,
)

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
                step_id="user", menu_options=["tuya_local", "tuya", "hholove_cloud"]
            )
        return await self._async_step_credentials("user", user_input)

    async def async_step_hholove_cloud(self, user_input=None) -> ConfigFlowResult:
        return await self._async_step_credentials("hholove_cloud", user_input)

    async def async_step_tuya(self, user_input=None) -> ConfigFlowResult:
        entry = (
            self._get_reconfigure_entry() if self.source == SOURCE_RECONFIGURE else None
        )
        return await self._async_transport("tuya", SMART_CONTROL, user_input, entry)

    async def async_step_tuya_local(self, user_input=None) -> ConfigFlowResult:
        entry = (
            self._get_reconfigure_entry() if self.source == SOURCE_RECONFIGURE else None
        )
        return await self._async_transport("tuya_local", LOCAL, user_input, entry)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        if CONF_TUYA_ENTRY in entry.data:
            return await self.async_step_tuya_reauth(user_input)
        return await self._async_step_credentials("reauth_confirm", user_input)

    async def async_step_tuya_reauth(self, user_input=None) -> ConfigFlowResult:
        return await self._async_transport(
            "tuya_reauth", SMART_CONTROL, user_input, self._get_reauth_entry()
        )

    async def async_step_reconfigure(self, user_input=None) -> ConfigFlowResult:
        if CONF_TUYA_ENTRY not in self._get_reconfigure_entry().data:
            return self.async_abort(reason="reauth_required")
        return self.async_show_menu(
            step_id="reconfigure",
            menu_options=["tuya_local", "tuya", "tuya_history"],
        )

    async def _async_transport(
        self,
        step: str,
        transport: str,
        user_input: dict[str, Any] | None,
        entry: ConfigEntry | None,
    ) -> ConfigFlowResult:
        devices = l1_devices(self.hass) if entry is None else {}
        if entry is None and not devices:
            return self.async_abort(reason="no_tuya_device")

        single_device = next(iter(devices)) if len(devices) == 1 else None
        errors = {}
        need_host = False
        if user_input is not None or (
            transport == LOCAL and (entry is not None or single_device is not None)
        ):
            values = user_input or {}
            if entry is None:
                target = devices.get(single_device or values.get(CONF_DEVICE_ID))
                if target is None:
                    return self.async_abort(reason="no_tuya_device")
                tuya_entry, device_id, title = target
                data = {
                    CONF_DEVICE_ID: device_id,
                    CONF_TUYA_ENTRY: tuya_entry,
                    CONF_HIDE_LEGACY: single_device is not None,
                }
            else:
                title = entry.title
                data = dict(entry.data)

            data[CONF_TUYA_TRANSPORT] = transport
            if transport == LOCAL:
                if CONF_LOCAL_HOST in values:
                    host = values[CONF_LOCAL_HOST].strip()
                    if host and not private_address(host):
                        errors[CONF_LOCAL_HOST] = "invalid_local_host"
                        need_host = True
                    elif host:
                        data[CONF_LOCAL_HOST] = host
                    else:
                        data.pop(CONF_LOCAL_HOST, None)
            else:
                key = values.get(CONF_TUYA_KEY, "").strip().removeprefix("Bearer ")
                if key or entry is None or step == "tuya_reauth":
                    data[CONF_TUYA_KEY] = key

            if not errors:
                client = None
                try:
                    client, _ = build_clients(self.hass, data)
                    await client.snapshot()
                except LocalKeyUnavailable:
                    errors["base"] = "local_key_unavailable"
                except LocalConnectionError:
                    errors["base"] = "cannot_connect_local"
                    need_host = True
                except TuyaAuthError:
                    errors["base"] = "invalid_tuya_key"
                except TuyaError:
                    errors["base"] = "cannot_connect_tuya"
                finally:
                    if isinstance(client, LocalControl):
                        await client.close()
                if not errors:
                    await self.async_set_unique_id(f"tuya:{data[CONF_DEVICE_ID]}")
                    if entry is not None:
                        self._abort_if_unique_id_mismatch()
                        return self.async_update_reload_and_abort(entry, data=data)
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(title=title, data=data)

        fields = {}
        if len(devices) > 1:
            fields[vol.Required(CONF_DEVICE_ID)] = SelectSelector(
                SelectSelectorConfig(
                    options=[
                        {"value": registry_id, "label": values[2]}
                        for registry_id, values in devices.items()
                    ]
                )
            )
        if transport == SMART_CONTROL:
            marker = (
                vol.Optional
                if entry and entry.data.get(CONF_TUYA_KEY) and step != "tuya_reauth"
                else vol.Required
            )
            fields[marker(CONF_TUYA_KEY)] = TextSelector(
                TextSelectorConfig(type=TextSelectorType.PASSWORD)
            )
        elif need_host:
            fields[vol.Optional(CONF_LOCAL_HOST)] = str

        schema = self.add_suggested_values_to_schema(
            vol.Schema(fields),
            {
                key: value
                for key, value in (user_input or {}).items()
                if key != CONF_TUYA_KEY
            },
        )
        return self.async_show_form(step_id=step, data_schema=schema, errors=errors)

    async def async_step_tuya_history(self, user_input=None) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        data = dict(entry.data)
        errors = {}
        if user_input is not None:
            project_id = user_input.get(CONF_PROJECT_ID, "").strip()
            project_secret = user_input.get(CONF_PROJECT_SECRET, "").strip()
            if project_id == data.get(CONF_PROJECT_ID) and not project_secret:
                project_secret = data.get(CONF_PROJECT_SECRET, "")
            region = user_input.get(CONF_PROJECT_REGION)
            for field in (CONF_PROJECT_ID, CONF_PROJECT_SECRET, CONF_PROJECT_REGION):
                data.pop(field, None)
            if bool(project_id) != bool(project_secret):
                errors["base"] = "project_credentials"
            elif project_id:
                data.update(
                    {CONF_PROJECT_ID: project_id, CONF_PROJECT_SECRET: project_secret}
                )
                if region:
                    data[CONF_PROJECT_REGION] = region
                if project_region(self.hass, data) is None:
                    errors["base"] = "project_region_required"
                else:
                    try:
                        _, project = build_clients(self.hass, data)
                        now = dt_util.utcnow()
                        await project.reports(
                            TuyaCoordinator.timestamp(now - timedelta(minutes=10)),
                            TuyaCoordinator.timestamp(now),
                        )
                    except TuyaError:
                        errors["base"] = "cannot_read_project"
            if not errors:
                return self.async_update_reload_and_abort(entry, data=data)

        fields = {
            vol.Optional(
                CONF_PROJECT_ID, default=entry.data.get(CONF_PROJECT_ID, "")
            ): str,
            vol.Optional(CONF_PROJECT_SECRET): TextSelector(
                TextSelectorConfig(type=TextSelectorType.PASSWORD)
            ),
        }
        if (
            CONF_PROJECT_REGION in entry.data
            or project_region(self.hass, entry.data) is None
        ):
            fields[vol.Optional(CONF_PROJECT_REGION)] = SelectSelector(
                SelectSelectorConfig(options=list(REGIONS))
            )
        suggested = (
            {CONF_PROJECT_REGION: entry.data[CONF_PROJECT_REGION]}
            if CONF_PROJECT_REGION in entry.data
            else {}
        )
        return self.async_show_form(
            step_id="tuya_history",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(fields), suggested
            ),
            errors=errors,
        )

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
