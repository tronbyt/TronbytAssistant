from __future__ import annotations

from typing import Any

from homeassistant.components.update import (
    UpdateDeviceClass,
    UpdateEntity,
    UpdateEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DATA_COORDINATOR, DOMAIN
from .device import build_device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = hass.data.get(DOMAIN, {}).get(DATA_COORDINATOR)
    if coordinator is None or not coordinator.data:
        return

    entities: list[TronbytFirmwareUpdateEntity] = []
    for device in coordinator.data:
        device_id = device.get("id")
        if device_id and device.get("firmware") is not None:
            entities.append(
                TronbytFirmwareUpdateEntity(coordinator, device_id, beta=False)
            )
            entities.append(
                TronbytFirmwareUpdateEntity(coordinator, device_id, beta=True)
            )

    if entities:
        async_add_entities(entities)


class TronbytFirmwareUpdateEntity(CoordinatorEntity, UpdateEntity):
    """Update entity exposing firmware version, release info, and OTA trigger."""

    _attr_has_entity_name = True
    _attr_device_class = UpdateDeviceClass.FIRMWARE

    def __init__(self, coordinator, device_id: str, *, beta: bool = False) -> None:
        super().__init__(coordinator)
        self._deviceid = device_id
        self._beta = beta
        if beta:
            self._attr_unique_id = f"tronbyt-firmware-beta-{device_id}"
            self._attr_translation_key = "beta_firmware"
            self._attr_entity_registry_enabled_default = False
        else:
            self._attr_unique_id = f"tronbyt-firmware-{device_id}"
            self._attr_translation_key = "firmware"
            self._attr_entity_registry_enabled_default = True

    def _device(self) -> dict[str, Any] | None:
        for device in self.coordinator.data or []:
            if device.get("id") == self._deviceid:
                return device
        return None

    def _firmware(self) -> dict[str, Any] | None:
        device = self._device()
        if device is None:
            return None
        firmware = device.get("firmware")
        return firmware if isinstance(firmware, dict) else None

    @property
    def available(self) -> bool:
        return self._firmware() is not None

    @property
    def device_info(self) -> dict[str, Any]:
        return build_device_info(self._device(), self._deviceid)

    @property
    def installed_version(self) -> str | None:
        fw = self._firmware()
        if fw and fw.get("installed_version"):
            return fw["installed_version"]
        device = self._device()
        if device is None:
            return None
        return (device.get("info") or {}).get("firmware_version")

    @property
    def latest_version(self) -> str | None:
        fw = self._firmware()
        if not fw:
            return None
        if self._beta:
            return fw.get("latest_beta_version") or self.installed_version
        return fw.get("latest_version")

    @property
    def in_progress(self) -> bool:
        fw = self._firmware()
        return bool(fw.get("pending_update", False)) if fw else False

    @property
    def release_url(self) -> str | None:
        fw = self._firmware()
        if not fw:
            return None
        if self._beta:
            return fw.get("beta_release_url")
        return fw.get("release_url")

    @property
    def supported_features(self) -> UpdateEntityFeature:
        features = UpdateEntityFeature.RELEASE_NOTES
        fw = self._firmware()
        if fw and fw.get("ota_supported"):
            features |= (
                UpdateEntityFeature.INSTALL | UpdateEntityFeature.SPECIFIC_VERSION
            )
        return features

    def version_is_newer(self, latest_version: str, installed_version: str) -> bool:
        fw = self._firmware()
        if fw is not None and installed_version == self.installed_version:
            if self._beta:
                if latest_version == fw.get("latest_beta_version"):
                    return bool(fw.get("beta_update_available", False))
                if latest_version == installed_version:
                    return False
            elif latest_version == fw.get("latest_version"):
                return bool(fw.get("update_available", False))
        return latest_version != installed_version

    async def async_release_notes(self) -> str | None:
        fw = self._firmware()
        if not fw:
            return None
        target_version = (
            fw.get("latest_beta_version") if self._beta else fw.get("latest_version")
        )
        if not target_version:
            return None
        notes = await self.coordinator.async_get_firmware_release_notes(
            self._deviceid, target_version
        )
        if not isinstance(notes, dict):
            return None
        body = notes.get("body")
        return body if isinstance(body, str) and body else None

    async def async_install(
        self, version: str | None, backup: bool, **kwargs: Any
    ) -> None:
        fw = self._firmware() or {}
        target_version = version
        if self._beta and target_version is None:
            target_version = fw.get("latest_beta_version")
            if not target_version:
                raise HomeAssistantError(
                    "No beta firmware update is currently available."
                )

        force = False
        if target_version is not None:
            if self._beta:
                is_standard_upgrade = target_version == fw.get(
                    "latest_beta_version"
                ) and bool(fw.get("beta_update_available", False))
            else:
                is_standard_upgrade = target_version == fw.get(
                    "latest_version"
                ) and bool(fw.get("update_available", False))
            force = not is_standard_upgrade

        await self.coordinator.async_trigger_ota(
            self._deviceid, version=target_version, force=force
        )
