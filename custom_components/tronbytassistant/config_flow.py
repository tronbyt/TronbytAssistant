"""Config, reauth, reconfigure, and options flows for TronbytAssistant."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlparse

from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol

from .api import (
    TronbytApiClient,
    TronbytAuthError,
    TronbytError,
    normalize_base_url,
)
from .const import CONF_API_URL, CONF_TOKEN, CONF_VERIFY_SSL, DOMAIN

USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_API_URL): str,
        vol.Required(CONF_TOKEN): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
        vol.Optional(CONF_VERIFY_SSL, default=True): bool,
    }
)

REAUTH_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_TOKEN): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
    }
)


class CannotConnect(HomeAssistantError):
    """Error to indicate we cannot connect."""


class InvalidAuth(HomeAssistantError):
    """Error to indicate there is invalid auth."""


class NoDevicesFound(HomeAssistantError):
    """Error to indicate no devices were returned."""


def _entry_title(api_url: str, devices: list[dict[str, Any]]) -> str:
    """Build a human-readable config entry title from the server URL."""
    parsed = urlparse(api_url)
    title = parsed.hostname or parsed.netloc or api_url
    if not title and devices:
        return str(devices[0]["name"])
    return title


async def validate_input(
    hass: HomeAssistant, data: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """Validate user input allows connecting and returns at least one device."""
    api_url = normalize_base_url(data[CONF_API_URL])
    token = str(data[CONF_TOKEN])
    verify_ssl = bool(data.get(CONF_VERIFY_SSL, True))

    session = async_get_clientsession(hass, verify_ssl=verify_ssl)
    client = TronbytApiClient(session, api_url, token)
    try:
        devices = await client.async_get_devices()
    except TronbytAuthError as err:
        raise InvalidAuth from err
    except TronbytError as err:
        raise CannotConnect from err

    if not devices:
        raise NoDevicesFound

    normalized: list[dict[str, Any]] = []
    for item in devices:
        device_id = item.get("id")
        if not device_id:
            continue
        name = item.get("displayName") or device_id
        normalized.append({"id": device_id, "name": name})

    if not normalized:
        raise NoDevicesFound

    return normalized


class TronbytAssistantConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for TronbytAssistant."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                api_url = normalize_base_url(user_input[CONF_API_URL])
            except ValueError:
                errors["base"] = "invalid_url"
            else:
                try:
                    devices = await validate_input(self.hass, user_input)
                except CannotConnect:
                    errors["base"] = "cannot_connect"
                except InvalidAuth:
                    errors["base"] = "invalid_api_key"
                except NoDevicesFound:
                    errors["base"] = "no_devices_found"
                else:
                    await self.async_set_unique_id(DOMAIN)
                    self._abort_if_unique_id_configured()

                    entry_data = {
                        CONF_API_URL: api_url,
                        CONF_TOKEN: user_input[CONF_TOKEN],
                        CONF_VERIFY_SSL: user_input.get(CONF_VERIFY_SSL, True),
                    }
                    return self.async_create_entry(
                        title=_entry_title(api_url, devices),
                        data=entry_data,
                    )

        schema = self.add_suggested_values_to_schema(USER_DATA_SCHEMA, user_input)
        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            errors=errors,
        )

    async def async_step_import(self, user_input: dict[str, Any]) -> ConfigFlowResult:
        """Handle YAML configuration import."""
        try:
            api_url = normalize_base_url(user_input.get(CONF_API_URL))
        except ValueError:
            return self.async_abort(reason="invalid_import")

        if not user_input.get(CONF_TOKEN):
            return self.async_abort(reason="invalid_import")

        try:
            devices = await validate_input(self.hass, user_input)
        except InvalidAuth:
            return self.async_abort(reason="invalid_api_key")
        except NoDevicesFound:
            return self.async_abort(reason="no_devices_found")
        except CannotConnect:
            return self.async_abort(reason="cannot_connect")

        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        entry_data = {
            CONF_API_URL: api_url,
            CONF_TOKEN: user_input[CONF_TOKEN],
            CONF_VERIFY_SSL: user_input.get(CONF_VERIFY_SSL, True),
        }
        return self.async_create_entry(
            title=_entry_title(api_url, devices),
            data=entry_data,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle initiation of re-authentication when the API key fails."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm and validate a replacement API key."""
        reauth_entry = self._get_reauth_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            candidate = {
                **reauth_entry.data,
                CONF_TOKEN: user_input[CONF_TOKEN],
            }
            try:
                await validate_input(self.hass, candidate)
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except InvalidAuth:
                errors["base"] = "invalid_api_key"
            except NoDevicesFound:
                errors["base"] = "no_devices_found"
            else:
                return self.async_update_reload_and_abort(
                    reauth_entry,
                    data_updates={CONF_TOKEN: user_input[CONF_TOKEN]},
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_DATA_SCHEMA,
            errors=errors,
            description_placeholders={
                "api_url": str(reauth_entry.data.get(CONF_API_URL, "")),
            },
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Allow reconfiguring server URL, API key, and SSL verification."""
        reconfigure_entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                api_url = normalize_base_url(user_input[CONF_API_URL])
            except ValueError:
                errors["base"] = "invalid_url"
            else:
                try:
                    devices = await validate_input(self.hass, user_input)
                except CannotConnect:
                    errors["base"] = "cannot_connect"
                except InvalidAuth:
                    errors["base"] = "invalid_api_key"
                except NoDevicesFound:
                    errors["base"] = "no_devices_found"
                else:
                    entry_data = {
                        CONF_API_URL: api_url,
                        CONF_TOKEN: user_input[CONF_TOKEN],
                        CONF_VERIFY_SSL: user_input.get(CONF_VERIFY_SSL, True),
                    }
                    return self.async_update_reload_and_abort(
                        reconfigure_entry,
                        title=_entry_title(api_url, devices),
                        data_updates=entry_data,
                    )

        suggested = user_input or {
            CONF_API_URL: reconfigure_entry.data.get(CONF_API_URL, ""),
            CONF_VERIFY_SSL: reconfigure_entry.data.get(CONF_VERIFY_SSL, True),
        }
        schema = self.add_suggested_values_to_schema(USER_DATA_SCHEMA, suggested)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=schema,
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Return the options flow handler."""
        return TronbytAssistantOptionsFlow()


class TronbytAssistantOptionsFlow(config_entries.OptionsFlow):
    """Handle options for the integration."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Allow updating connection settings via the options dialog."""
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                api_url = normalize_base_url(user_input[CONF_API_URL])
            except ValueError:
                errors["base"] = "invalid_url"
            else:
                try:
                    devices = await validate_input(self.hass, user_input)
                except CannotConnect:
                    errors["base"] = "cannot_connect"
                except InvalidAuth:
                    errors["base"] = "invalid_api_key"
                except NoDevicesFound:
                    errors["base"] = "no_devices_found"
                else:
                    updated_data = {
                        CONF_API_URL: api_url,
                        CONF_TOKEN: user_input[CONF_TOKEN],
                        CONF_VERIFY_SSL: user_input.get(CONF_VERIFY_SSL, True),
                    }
                    self.hass.config_entries.async_update_entry(
                        self.config_entry,
                        title=_entry_title(api_url, devices),
                        data=updated_data,
                    )
                    self.hass.config_entries.async_schedule_reload(
                        self.config_entry.entry_id
                    )
                    return self.async_create_entry(title="", data={})

        suggested = user_input or {
            CONF_API_URL: self.config_entry.data.get(CONF_API_URL, ""),
            CONF_VERIFY_SSL: self.config_entry.data.get(CONF_VERIFY_SSL, True),
        }
        schema = self.add_suggested_values_to_schema(USER_DATA_SCHEMA, suggested)
        return self.async_show_form(
            step_id="init",
            data_schema=schema,
            errors=errors,
        )
