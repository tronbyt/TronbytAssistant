"""DataUpdateCoordinator for TronbytAssistant."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    TronbytApiClient,
    TronbytAuthError,
    TronbytError,
    TronbytForbiddenError,
)
from .const import DEFAULT_POLL_INTERVAL, DOMAIN, MAX_CONCURRENT_REQUESTS

_LOGGER = logging.getLogger(__name__)

type TronbytConfigEntry = ConfigEntry[TronbytCoordinator]


def normalize_device_payload(
    payload: Mapping[str, Any],
    installations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Normalize a raw Tronbyt v0 device payload into internal state."""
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
        "name": payload.get("displayName") or payload.get("name") or payload.get("id"),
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


class TronbytCoordinator(DataUpdateCoordinator[dict[str, dict[str, Any]]]):
    """Coordinate Tronbyt device state via shared API polling."""

    config_entry: TronbytConfigEntry | None

    def __init__(
        self,
        hass: HomeAssistant,
        client: TronbytApiClient,
        config_entry: TronbytConfigEntry | None = None,
    ) -> None:
        self.client = client
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=f"{DOMAIN}_devices",
            update_interval=timedelta(seconds=DEFAULT_POLL_INTERVAL),
        )

    async def _async_fetch_installations(self, device_id: str) -> list[dict[str, Any]]:
        """Fetch installations for a single device with bounded concurrency."""
        async with self._semaphore:
            return await self.client.async_get_installations(device_id)

    async def _async_update_data(self) -> dict[str, dict[str, Any]]:
        """Fetch devices and installations from the Tronbyt server."""
        try:
            raw_devices = await self.client.async_get_devices()
        except TronbytAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN,
                translation_key="invalid_api_key",
            ) from err
        except TronbytError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err)},
            ) from err

        devices: dict[str, dict[str, Any]] = {}
        device_ids: list[str] = []
        for item in raw_devices:
            device_id = item.get("id")
            if not device_id or not isinstance(device_id, str):
                continue
            devices[device_id] = normalize_device_payload(item)
            device_ids.append(device_id)

        if not devices:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="no_devices_found",
            )

        results = await asyncio.gather(
            *(self._async_fetch_installations(did) for did in device_ids),
            return_exceptions=True,
        )
        for device_id, result in zip(device_ids, results, strict=True):
            if isinstance(result, TronbytAuthError):
                raise ConfigEntryAuthFailed(
                    translation_domain=DOMAIN,
                    translation_key="invalid_api_key",
                ) from result
            if isinstance(result, BaseException):
                _LOGGER.warning(
                    "Failed to fetch installations for %s: %s",
                    device_id,
                    result,
                )
                devices[device_id]["installations"] = []
            else:
                devices[device_id]["installations"] = result

        self._async_prune_stale_devices(set(devices))
        return devices

    def _async_prune_stale_devices(self, active_ids: set[str]) -> None:
        """Remove devices from the device registry that no longer exist on the server."""
        if self.config_entry is None:
            return
        device_reg = dr.async_get(self.hass)
        for device_entry in dr.async_entries_for_config_entry(
            device_reg, self.config_entry.entry_id
        ):
            tronbyt_ids = {
                identifier
                for domain, identifier in device_entry.identifiers
                if domain == DOMAIN
            }
            if tronbyt_ids and not (tronbyt_ids & active_ids):
                _LOGGER.debug(
                    "Removing stale Tronbyt device %s (%s)",
                    device_entry.name,
                    ", ".join(sorted(tronbyt_ids)),
                )
                device_reg.async_update_device(
                    device_id=device_entry.id,
                    remove_config_entry_id=self.config_entry.entry_id,
                )

    async def async_reboot_device(self, device_id: str) -> None:
        """Reboot a Tronbyt device."""
        try:
            await self.client.async_reboot_device(device_id)
        except TronbytError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="reboot_failed",
                translation_placeholders={"device_id": device_id, "error": str(err)},
            ) from err

    async def async_trigger_ota(
        self,
        device_id: str,
        version: str | None = None,
        force: bool = False,
    ) -> None:
        """Trigger an OTA firmware update for a device."""
        try:
            await self.client.async_trigger_ota(device_id, version=version, force=force)
        except TronbytForbiddenError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="ota_requires_user_api_key",
            ) from err
        except TronbytError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="ota_failed",
                translation_placeholders={"device_id": device_id, "error": str(err)},
            ) from err

        await self.async_request_refresh()

    async def async_get_firmware_release_notes(
        self, device_id: str, version: str | None = None
    ) -> dict[str, Any] | None:
        """Fetch cached firmware release notes, returning None on error or 404."""
        try:
            return await self.client.async_get_firmware_release_notes(
                device_id, version=version
            )
        except TronbytError as err:
            _LOGGER.warning(
                "Failed to fetch firmware release notes for %s: %s",
                device_id,
                err,
            )
            return None

    async def async_update_firmware_settings(
        self, device_id: str, payload: dict[str, Any]
    ) -> None:
        """Update device firmware settings and refresh coordinator state."""
        try:
            await self.client.async_update_firmware_settings(device_id, payload)
        except TronbytError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="firmware_settings_failed",
                translation_placeholders={"device_id": device_id, "error": str(err)},
            ) from err

        await self.async_request_refresh()

    async def async_patch_device(self, device_id: str, payload: dict[str, Any]) -> None:
        """Patch device properties and update local state without re-fetching installations."""
        try:
            device_payload = await self.client.async_patch_device(device_id, payload)
        except TronbytError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="device_update_failed",
                translation_placeholders={"device_id": device_id, "error": str(err)},
            ) from err

        existing_installations: list[dict[str, Any]] = []
        if self.data and device_id in self.data:
            existing_installations = list(
                self.data[device_id].get("installations") or []
            )

        self._merge_device_update(device_id, device_payload, existing_installations)
        if self.data is not None:
            self.async_set_updated_data(self.data)

    async def async_patch_installation(
        self, device_id: str, installation_id: str, payload: dict[str, Any]
    ) -> None:
        """Patch an installation and merge the response into local state."""
        try:
            installation_payload = await self.client.async_patch_installation(
                device_id, installation_id, payload
            )
        except TronbytError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="installation_update_failed",
                translation_placeholders={
                    "installation_id": installation_id,
                    "error": str(err),
                },
            ) from err

        self._merge_installation_update(device_id, installation_payload)
        if self.data is not None:
            self.async_set_updated_data(self.data)

    def _merge_device_update(
        self,
        device_id: str,
        device_payload: Mapping[str, Any],
        installations: list[dict[str, Any]],
    ) -> None:
        """Merge an updated device payload into the coordinator cache."""
        if not self.data or device_id not in self.data:
            return
        self.data[device_id] = normalize_device_payload(device_payload, installations)

    def _merge_installation_update(
        self,
        device_id: str,
        installation_payload: dict[str, Any],
    ) -> None:
        """Merge an updated installation into the coordinator cache."""
        if not self.data or device_id not in self.data:
            return

        install_id = installation_payload.get("id")
        if not install_id:
            return

        device = self.data[device_id]
        installs: list[dict[str, Any]] = device.setdefault("installations", [])
        for idx, install in enumerate(installs):
            if install.get("id") == install_id:
                installs[idx] = installation_payload
                return
        installs.append(installation_payload)
