"""Configure a local connection to a Tuya Smart Open-Top L1."""

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig

from .const import CONF_LOCAL_HOST, CONF_TUYA_ENTRY, DOMAIN
from .tuya import l1_devices
from .tuya_lan import (
    LocalConnectionError,
    LocalControl,
    LocalKeyUnavailable,
    private_address,
)


class HholoveConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up local access using the existing Tuya device."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Connect to an L1 already set up in the Tuya integration."""
        return await self._async_connect("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Update the address of the configured L1."""
        entry = self._get_reconfigure_entry()
        if CONF_TUYA_ENTRY not in entry.data:
            return self.async_abort(reason="local_setup_required")
        return await self._async_connect("reconfigure", user_input, entry)

    async def _async_connect(
        self,
        step: str,
        user_input: dict[str, Any] | None,
        entry: ConfigEntry | None = None,
    ) -> ConfigFlowResult:
        devices = l1_devices(self.hass) if entry is None else {}
        if entry is None and not devices:
            return self.async_abort(reason="no_tuya_device")

        single_device = next(iter(devices)) if len(devices) == 1 else None
        errors = {}
        need_host = entry is not None
        if user_input is not None or single_device is not None:
            values = user_input or {}
            if entry is None:
                target = devices.get(single_device or values.get(CONF_DEVICE_ID))
                if target is None:
                    return self.async_abort(reason="no_tuya_device")
                tuya_entry, device_id, title = target
            else:
                tuya_entry = entry.data[CONF_TUYA_ENTRY]
                device_id = entry.data[CONF_DEVICE_ID]
                title = entry.title

            host = values.get(CONF_LOCAL_HOST, "").strip()
            if host and not private_address(host):
                errors[CONF_LOCAL_HOST] = "invalid_local_host"
                need_host = True
            else:
                client = LocalControl(self.hass, tuya_entry, device_id, host or None)
                try:
                    await client.snapshot()
                except LocalKeyUnavailable:
                    errors["base"] = "local_key_unavailable"
                except LocalConnectionError:
                    errors["base"] = "cannot_connect_local"
                    need_host = True
                finally:
                    await client.close()

            if not errors:
                data = {CONF_DEVICE_ID: device_id, CONF_TUYA_ENTRY: tuya_entry}
                if host:
                    data[CONF_LOCAL_HOST] = host
                await self.async_set_unique_id(f"tuya:{device_id}")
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
        if need_host:
            fields[vol.Optional(CONF_LOCAL_HOST)] = str

        suggested = user_input
        if suggested is None and entry is not None:
            suggested = entry.data
        return self.async_show_form(
            step_id=step,
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(fields), dict(suggested or {})
            ),
            errors=errors,
        )
