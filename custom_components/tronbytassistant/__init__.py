from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Mapping
from datetime import timedelta
from typing import Any
from urllib.parse import urlparse

import aiohttp
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.typing import ConfigType
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util.color import color_rgb_to_hex, color_name_to_rgb

from .const import (
    ATTR_ARGS,
    ATTR_BACKGROUND_COLOR,
    ATTR_COALESCE_ID,
    ATTR_COLOR,
    ATTR_CONTENT,
    ATTR_CONTENT_ID,
    ATTR_CONT_TYPE,
    ATTR_CUSTOM_CONT,
    ATTR_DEVICENANME,
    ATTR_DEVICE_IDS,
    ATTR_EMOJI,
    ATTR_FONT,
    ATTR_PUBLISH_TYPE,
    ATTR_TEXT_TYPE,
    ATTR_TITLE_COLOR,
    ATTR_TITLE_CONTENT,
    ATTR_TITLE_FONT,
    CONF_API_URL,
    CONF_TOKEN,
    CONF_VERIFY_SSL,
    DATA_COORDINATOR,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.LIGHT,
    Platform.SWITCH,
    Platform.NUMBER,
    Platform.TIME,
    Platform.SELECT,
    Platform.BUTTON,
    Platform.TEXT,
    Platform.UPDATE,
]

DATA_CONFIG = "config"
DATA_SERVICES_REGISTERED = "services_registered"

DEFAULT_PUBLISH_TYPE = "foreground"
TEXT_TYPE_REGULAR = "regular"
TEXT_TYPE_TITLE = "title"
CONTENT_TYPE_BUILT_IN = "builtin"
CONTENT_TYPE_CUSTOM = "custom"

CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Schema(
            {
                vol.Required(CONF_API_URL): cv.string,
                vol.Required(CONF_TOKEN): cv.string,
                vol.Optional(CONF_VERIFY_SSL, default=True): cv.boolean,
            }
        ),
    },
    extra=vol.ALLOW_EXTRA,
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Support YAML imports by launching a config flow."""
    hass.data.setdefault(DOMAIN, {})

    if DOMAIN not in config:
        return True

    existing_entries = hass.config_entries.async_entries(DOMAIN)
    if existing_entries:
        hass.async_create_task(
            hass.config_entries.async_reload(existing_entries[0].entry_id)
        )
        return True

    hass.async_create_task(
        hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_IMPORT},
            data=config[DOMAIN],
        )
    )

    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the integration from a config entry."""
    hass.data.setdefault(DOMAIN, {})

    conf = _clone_config(entry.data)
    try:
        conf[CONF_API_URL] = _normalize_base_url(conf[CONF_API_URL])
    except ValueError as err:
        raise HomeAssistantError(
            "Tronbyt base URL must include the protocol (e.g. https://host)"
        ) from err

    verify_ssl = cv.boolean(conf.get(CONF_VERIFY_SSL, True))
    conf[CONF_VERIFY_SSL] = verify_ssl

    coordinator = TronbytCoordinator(
        hass,
        conf[CONF_API_URL],
        conf[CONF_TOKEN],
        verify_ssl,
    )
    await coordinator.async_config_entry_first_refresh()

    hass.data[DOMAIN][DATA_CONFIG] = conf
    hass.data[DOMAIN][DATA_COORDINATOR] = coordinator

    await _async_register_services(hass, coordinator)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the integration."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if not unload_ok:
        return False

    data = hass.data.get(DOMAIN)
    if data is not None:
        data.pop(DATA_CONFIG, None)
        data.pop(DATA_COORDINATOR, None)
        if data.get(DATA_SERVICES_REGISTERED):
            _async_remove_services(hass)

    return True


async def _async_register_services(
    hass: HomeAssistant, coordinator: "TronbytCoordinator"
) -> None:
    """Register the Tronbyt service handlers once."""
    data = hass.data.setdefault(DOMAIN, {})
    if data.get(DATA_SERVICES_REGISTERED):
        return

    session = async_get_clientsession(hass, verify_ssl=coordinator.verify_ssl)
    device_reg = dr.async_get(hass)

    def _get_device_maps() -> tuple[
        dict[str, dict[str, Any]], dict[str, dict[str, Any]]
    ]:
        devices = coordinator.data or []
        if not devices:
            raise HomeAssistantError(
                "No Tronbyt devices are loaded. Reload the integration."
            )
        return (
            {device["name"]: device for device in devices},
            {device["id"]: device for device in devices},
        )

    def _resolve_devices(call: ServiceCall) -> list[dict[str, Any]]:
        names_map, ids_map = _get_device_maps()
        resolved: list[dict[str, Any]] = []
        seen: set[str] = set()

        raw_ids = call.data.get(ATTR_DEVICE_IDS)
        if raw_ids:
            ids = raw_ids if isinstance(raw_ids, list) else [raw_ids]
            for device_id in ids:
                entry = device_reg.async_get(device_id)
                if entry is None:
                    raise HomeAssistantError(
                        f"Device {device_id} is not registered in Home Assistant."
                    )

                tronbyt_ids = [
                    identifier
                    for domain, identifier in entry.identifiers
                    if domain == DOMAIN
                ]
                if not tronbyt_ids:
                    raise HomeAssistantError(
                        f"Device {device_id} is not managed by TronbytAssistant."
                    )

                matched_device = next(
                    (ids_map[tid] for tid in tronbyt_ids if tid in ids_map), None
                )
                if matched_device is None:
                    device_label = entry.name_by_user or entry.name or device_id
                    raise HomeAssistantError(
                        f"Tronbyt device {device_label!r} is not available. "
                        f"Registered Tronbyt identifiers: {', '.join(sorted(tronbyt_ids))}."
                    )

                if matched_device["id"] not in seen:
                    resolved.append(matched_device)
                    seen.add(matched_device["id"])

        raw_names = call.data.get(ATTR_DEVICENANME)
        if raw_names:
            names = raw_names if isinstance(raw_names, list) else [raw_names]
            for name in names:
                device = names_map.get(name)
                if device is None:
                    raise HomeAssistantError(f"{name} is not a known Tronbyt device.")
                if device["id"] not in seen:
                    resolved.append(device)
                    seen.add(device["id"])

        if not resolved:
            raise HomeAssistantError("You must select at least one Tronbyt device.")
        return resolved

    def validateid(input_value: str) -> bool:
        """Check if the string contains only A-Z, a-z, and 0-9."""
        pattern = r"^[A-Za-z0-9]+$"
        return bool(re.match(pattern, input_value))

    def validate_coalesce_id(input_value: str) -> bool:
        """Check if the coalesce ID is valid (alphanumeric, underscore, dash, max 64 chars)."""
        if len(input_value) > 64:
            return False
        pattern = r"^[A-Za-z0-9_-]+$"
        return bool(re.match(pattern, input_value))

    async def request(
        method: str,
        webhook_url: str,
        payload: dict[str, Any],
    ) -> None:
        headers = tronbyt_headers()
        async with session.request(
            method, webhook_url, json=payload, headers=headers
        ) as response:
            if response.status != 200:
                error = await response.text()
                _LOGGER.error("%s", error)
                raise HomeAssistantError(error)

    def tronbyt_headers() -> dict[str, str]:
        return {
            "Authorization": f"Bearer {coordinator.token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _normalize_color(value: Any | None, field: str) -> str | None:
        """Convert Home Assistant color selector output to hex."""
        if value is None:
            return None
        if isinstance(value, str):
            if value.startswith("#") and len(value) in (4, 7):
                return value
            try:
                value = color_name_to_rgb(value)
            except ValueError as err:
                raise HomeAssistantError(
                    f"{field} contains an unknown color name (received {value!r})."
                ) from err
        if isinstance(value, (list, tuple)):
            if len(value) != 3:
                raise HomeAssistantError(
                    f"{field} must contain three RGB values (received {value!r})."
                )
            try:
                r, g, b = map(int, value)
            except (TypeError, ValueError) as err:
                raise HomeAssistantError(
                    f"{field} must contain numeric RGB values."
                ) from err
            if not all(0 <= c <= 255 for c in (r, g, b)):
                raise HomeAssistantError(
                    f"{field} RGB values must be between 0 and 255 (received {value!r})."
                )
            return color_rgb_to_hex(r, g, b)

        raise HomeAssistantError(
            f"{field} must be provided as a hex or named color string."
        )

    async def handle_push_or_text(call: ServiceCall, is_text: bool) -> None:
        contentid = call.data.get(ATTR_CONTENT_ID)
        coalesce_id = call.data.get(ATTR_COALESCE_ID)
        publishtype = call.data.get(ATTR_PUBLISH_TYPE, DEFAULT_PUBLISH_TYPE)
        targets = _resolve_devices(call)

        if coalesce_id:
            coalesce_id = str(coalesce_id)
            if not validate_coalesce_id(coalesce_id):
                raise HomeAssistantError(
                    "Coalesce ID must be at most 64 characters and contain only "
                    "letters, numbers, underscores, or dashes."
                )

        arguments: dict[str, Any] = {}
        if is_text:
            title = call.data.get(ATTR_TITLE_CONTENT)
            texttype = call.data.get(ATTR_TEXT_TYPE)
            if not texttype:
                texttype = TEXT_TYPE_TITLE if title else TEXT_TYPE_REGULAR
            content = f"text-{texttype}"
            arguments["content"] = call.data.get(ATTR_CONTENT)
            arguments["font"] = call.data.get(ATTR_FONT)
            arguments["color"] = _normalize_color(call.data.get(ATTR_COLOR), ATTR_COLOR)
            arguments["title"] = title
            arguments["titlecolor"] = _normalize_color(
                call.data.get(ATTR_TITLE_COLOR),
                ATTR_TITLE_COLOR,
            )
            arguments["titlefont"] = call.data.get(ATTR_TITLE_FONT)
            arguments["background_color"] = _normalize_color(
                call.data.get(ATTR_BACKGROUND_COLOR),
                ATTR_BACKGROUND_COLOR,
            )
            arguments["emoji"] = call.data.get(ATTR_EMOJI)
        else:
            contenttype = call.data.get(ATTR_CONT_TYPE)
            custom_content = call.data.get(ATTR_CUSTOM_CONT)
            if not contenttype:
                contenttype = (
                    CONTENT_TYPE_CUSTOM if custom_content else CONTENT_TYPE_BUILT_IN
                )

            if contenttype == CONTENT_TYPE_BUILT_IN:
                content = call.data.get(ATTR_CONTENT)
            elif contenttype == CONTENT_TYPE_CUSTOM:
                content = custom_content

                args = call.data.get(ATTR_ARGS) or []
                if isinstance(args, str):
                    args = args.split(";")
                for pair in args:
                    if not pair:
                        continue
                    if "=" not in pair:
                        raise HomeAssistantError(
                            "Arguments must be provided as key=value pairs"
                        )
                    key, value = pair.split("=", maxsplit=1)
                    arguments[key] = value
            else:
                raise HomeAssistantError(f"Unsupported content type: {contenttype}")

        refresh_needed = False
        for item in targets:
            deviceid = item["id"]
            api_url = f"{coordinator.base_url}/v0/devices/{deviceid}/push_app"
            body = {
                "config": arguments,
                "app_id": content,
                "installationID": contentid,
            }
            if coalesce_id:
                body["coalesceID"] = coalesce_id
            if publishtype:
                body["publish"] = publishtype
            await request("POST", api_url, body)
            refresh_needed = True

        if refresh_needed:
            await coordinator.async_request_refresh()

    async def pixlet_push(call: ServiceCall) -> None:
        await handle_push_or_text(call, is_text=False)

    async def pixlet_text(call: ServiceCall) -> None:
        await handle_push_or_text(call, is_text=True)

    async def pixlet_delete(call: ServiceCall) -> None:
        contentid = call.data.get(ATTR_CONTENT_ID)
        if not validateid(contentid):
            _LOGGER.error("Content ID must contain characters A-Z, a-z or 0-9")
            raise HomeAssistantError(
                "Content ID must contain characters A-Z, a-z or 0-9"
            )

        targets = _resolve_devices(call)
        refresh_needed = False
        for item in targets:
            deviceid = item["id"]
            url = f"{coordinator.base_url}/v0/devices/{deviceid}/installations/{contentid}"
            await request("DELETE", url, {})
            refresh_needed = True

        if refresh_needed:
            await coordinator.async_request_refresh()

    async def handle_installation_update(
        call: ServiceCall, payload: dict[str, Any]
    ) -> None:
        contentid = call.data.get(ATTR_CONTENT_ID)
        if not validateid(contentid):
            _LOGGER.error("Content ID must contain characters A-Z, a-z or 0-9")
            raise HomeAssistantError(
                "Content ID must contain characters A-Z, a-z or 0-9"
            )

        targets = _resolve_devices(call)
        refresh_needed = False
        for item in targets:
            deviceid = item["id"]
            endpoint = f"{coordinator.base_url}/v0/devices/{deviceid}/installations/{contentid}"
            await request("PATCH", endpoint, payload)
            refresh_needed = True

        if refresh_needed:
            await coordinator.async_request_refresh()

    hass.services.async_register(DOMAIN, "push", pixlet_push)
    hass.services.async_register(DOMAIN, "text", pixlet_text)
    hass.services.async_register(DOMAIN, "delete", pixlet_delete)

    data[DATA_SERVICES_REGISTERED] = True


def _async_remove_services(hass: HomeAssistant) -> None:
    """Remove domain services."""
    for service in (
        "push",
        "text",
        "delete",
    ):
        hass.services.async_remove(DOMAIN, service)
    hass.data.setdefault(DOMAIN, {})[DATA_SERVICES_REGISTERED] = False


def _normalize_base_url(url: str) -> str:
    if not url:
        raise ValueError
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        raise ValueError
    path = parsed.path.rstrip("/")
    normalized = f"{parsed.scheme}://{parsed.netloc}"
    if path:
        normalized += path
    return normalized


def _clone_config(value: Any) -> Any:
    """Clone Home Assistant entry data into mutable structures."""
    if isinstance(value, Mapping):
        return {key: _clone_config(val) for key, val in value.items()}
    if isinstance(value, list):
        return [_clone_config(item) for item in value]
    return value


class TronbytCoordinator(DataUpdateCoordinator[list[dict[str, Any]]]):
    """Coordinate Tronbyt device state via a shared API call."""

    def __init__(
        self, hass: HomeAssistant, base_url: str, token: str, verify_ssl: bool
    ) -> None:
        self._base_url = base_url
        self._token = token
        self._verify_ssl = verify_ssl
        super().__init__(
            hass,
            _LOGGER,
            name="tronbytassistant_devices",
            update_interval=timedelta(seconds=30),
        )

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def token(self) -> str:
        return self._token

    @property
    def verify_ssl(self) -> bool:
        return self._verify_ssl

    def _get_api_headers(self, content_type: str | None = None) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
        }
        if content_type:
            headers["Content-Type"] = content_type
        return headers

    async def _async_update_data(self) -> list[dict[str, Any]]:
        session = async_get_clientsession(self.hass, verify_ssl=self._verify_ssl)
        endpoint = f"{self._base_url}/v0/devices"
        headers = self._get_api_headers()
        try:
            async with session.get(endpoint, headers=headers) as response:
                if response.status == 401:
                    raise UpdateFailed("Invalid Tronbyt API key.")
                if response.status != 200:
                    error = await response.text()
                    raise UpdateFailed(
                        f"Failed to fetch devices ({response.status}): {error}"
                    )
                payload = await response.json()
        except aiohttp.ClientError as err:
            raise UpdateFailed(f"Error connecting to Tronbyt: {err}") from err

        devices: list[dict[str, Any]] = []
        install_tasks = []
        for item in payload.get("devices", []):
            device_id = item.get("id")
            if not device_id:
                continue

            devices.append(self._normalize_device_payload(item))
            install_tasks.append(self._async_fetch_installations(session, device_id))

        if not devices:
            raise UpdateFailed("No Tronbyt devices were returned by the server.")

        if install_tasks:
            results = await asyncio.gather(*install_tasks, return_exceptions=True)
            for device, result in zip(devices, results):
                if isinstance(result, Exception):
                    _LOGGER.warning(
                        "Failed to fetch installations for %s: %s",
                        device["id"],
                        result,
                    )
                    device["installations"] = []
                else:
                    device["installations"] = result

        return devices

    async def async_reboot_device(self, deviceid: str) -> None:
        session = async_get_clientsession(self.hass, verify_ssl=self._verify_ssl)
        url = f"{self._base_url}/v0/devices/{deviceid}/reboot"
        headers = self._get_api_headers()
        async with session.post(url, headers=headers) as response:
            if response.status != 200:
                error = await response.text()
                raise HomeAssistantError(f"Failed to reboot device {deviceid}: {error}")

    async def async_trigger_ota(
        self,
        deviceid: str,
        version: str | None = None,
        force: bool = False,
    ) -> None:
        session = async_get_clientsession(self.hass, verify_ssl=self._verify_ssl)
        url = f"{self._base_url}/v0/devices/{deviceid}/ota"
        headers = self._get_api_headers("application/json")
        payload: dict[str, Any] = {}
        if version:
            payload["version"] = version
        if force:
            payload["force"] = True
        async with session.post(url, headers=headers, json=payload) as response:
            if response.status == 403:
                raise HomeAssistantError(
                    "OTA firmware updates require a User API key. "
                    "Please update your API key in the TronbytAssistant integration options."
                )
            if response.status not in (200, 202):
                error = await response.text()
                raise HomeAssistantError(
                    f"Failed to trigger OTA update for {deviceid}: {error}"
                )

        await self.async_request_refresh()

    async def async_get_firmware_release_notes(
        self, deviceid: str, version: str | None = None
    ) -> dict[str, Any] | None:
        session = async_get_clientsession(self.hass, verify_ssl=self._verify_ssl)
        url = f"{self._base_url}/v0/devices/{deviceid}/firmware/release_notes"
        headers = self._get_api_headers()
        params = {"version": version} if version else None
        try:
            async with session.get(url, headers=headers, params=params) as response:
                if response.status == 404:
                    return None
                if response.status != 200:
                    error = await response.text()
                    _LOGGER.warning(
                        "Failed to fetch firmware release notes for %s (%s): %s",
                        deviceid,
                        response.status,
                        error,
                    )
                    return None
                return await response.json()
        except aiohttp.ClientError as err:
            _LOGGER.warning(
                "Error fetching firmware release notes for %s: %s", deviceid, err
            )
            return None

    async def async_update_firmware_settings(
        self, deviceid: str, payload: dict[str, Any]
    ) -> None:
        session = async_get_clientsession(self.hass, verify_ssl=self._verify_ssl)
        url = f"{self._base_url}/v0/devices/{deviceid}/update_firmware_settings"
        headers = self._get_api_headers("application/json")
        async with session.post(url, headers=headers, json=payload) as response:
            if response.status != 200:
                error = await response.text()
                raise HomeAssistantError(
                    f"Failed to update firmware settings for {deviceid}: {error}"
                )

        await self.async_request_refresh()

    async def async_patch_device(self, deviceid: str, payload: dict[str, Any]) -> None:
        session = async_get_clientsession(self.hass, verify_ssl=self._verify_ssl)
        url = f"{self._base_url}/v0/devices/{deviceid}"
        headers = self._get_api_headers("application/json")

        async with session.patch(url, headers=headers, json=payload) as response:
            if response.status != 200:
                error = await response.text()
                raise HomeAssistantError(f"Failed to update device {deviceid}: {error}")

            device_payload = await response.json()

        install_payload = await self._async_fetch_installations(session, deviceid)

        self._merge_device_update(deviceid, device_payload, install_payload)

        self.async_set_updated_data(self.data)

    async def async_patch_installation(
        self, deviceid: str, installation_id: str, payload: dict[str, Any]
    ) -> None:
        session = async_get_clientsession(self.hass, verify_ssl=self._verify_ssl)
        url = f"{self._base_url}/v0/devices/{deviceid}/installations/{installation_id}"
        headers = self._get_api_headers("application/json")

        async with session.patch(url, headers=headers, json=payload) as response:
            if response.status != 200:
                error = await response.text()
                raise HomeAssistantError(
                    f"Failed to update installation {installation_id}: {error}"
                )

            installation_payload = await response.json()

        self._merge_installation_update(deviceid, installation_payload)
        self.async_set_updated_data(self.data)

    async def _async_fetch_installations(
        self, session: aiohttp.ClientSession, deviceid: str
    ) -> list[dict[str, Any]]:
        url = f"{self._base_url}/v0/devices/{deviceid}/installations"
        headers = self._get_api_headers()
        async with session.get(url, headers=headers) as response:
            if response.status != 200:
                error = await response.text()
                raise UpdateFailed(
                    f"Failed to fetch installations for {deviceid}: {error}"
                )
            payload = await response.json()
        return payload.get("installations", [])

    def _merge_device_update(
        self,
        deviceid: str,
        device_payload: dict[str, Any],
        installations: list[dict[str, Any]],
    ) -> None:
        if not self.data:
            return

        for idx, device in enumerate(self.data):
            if device.get("id") != deviceid:
                continue

            updated = self._normalize_device_payload(device_payload, installations)

            self.data[idx] = updated
            break

    def _normalize_device_payload(
        self,
        payload: dict[str, Any],
        installations: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        night = payload.get("nightMode") or {}
        dim = payload.get("dimMode") or {}
        info = payload.get("info") or {}
        firmware_raw = payload.get("firmware")
        firmware = (
            {
                "ota_supported": bool(firmware_raw.get("otaSupported", False)),
                "installed_version": firmware_raw.get("installedVersion") or None,
                "latest_version": firmware_raw.get("latestVersion") or None,
                "update_available": bool(firmware_raw.get("updateAvailable", False)),
                "latest_beta_version": firmware_raw.get("latestBetaVersion") or None,
                "beta_update_available": bool(
                    firmware_raw.get("betaUpdateAvailable", False)
                ),
                "beta_release_url": firmware_raw.get("betaReleaseUrl") or None,
                "pending_update": bool(firmware_raw.get("pendingUpdate", False)),
                "release_url": firmware_raw.get("releaseUrl") or None,
            }
            if isinstance(firmware_raw, Mapping)
            else None
        )

        return {
            "id": payload.get("id"),
            "name": payload.get("displayName")
            or payload.get("name")
            or payload.get("id"),
            "type": payload.get("type"),
            "notes": payload.get("notes"),
            "interval": payload.get("intervalSec"),
            "brightness": payload.get("brightness"),
            "night_mode": {
                "enabled": night.get("enabled"),
                "app": night.get("app"),
                "start": night.get("startTime"),
                "end": night.get("endTime"),
                "brightness": night.get("brightness"),
            },
            "dim_mode": {
                "start": dim.get("startTime"),
                "brightness": dim.get("brightness"),
            },
            "pinned_app": payload.get("pinnedApp"),
            "auto_dim": payload.get("autoDim"),
            "info": {
                "firmware_version": info.get("firmwareVersion"),
                "firmware_type": info.get("firmwareType"),
                "protocol_version": info.get("protocolVersion"),
                "protocol_type": info.get("protocolType"),
                "mac_address": info.get("macAddress"),
                "ssid": info.get("ssid"),
                "wifi_power_save": info.get("wifiPowerSave"),
                "skip_display_version": info.get("skipDisplayVersion"),
                "ap_mode": info.get("apMode"),
                "prefer_ipv6": info.get("preferIPv6"),
                "swap_colors": info.get("swapColors"),
                "image_url": info.get("imageUrl"),
                "hostname": info.get("hostname"),
                "sntp_server": info.get("sntpServer"),
                "syslog_addr": info.get("syslogAddr"),
            },
            "firmware": firmware,
            "installations": installations if installations is not None else [],
        }

    def _merge_installation_update(
        self, deviceid: str, installation_payload: dict[str, Any]
    ) -> None:
        if not self.data:
            return

        install_id = installation_payload.get("id")
        if not install_id:
            return

        for device in self.data:
            if device.get("id") != deviceid:
                continue
            installs = device.setdefault("installations", [])
            for idx, install in enumerate(installs):
                if install.get("id") == install_id:
                    installs[idx] = installation_payload
                    break
            else:
                installs.append(installation_payload)
            break
