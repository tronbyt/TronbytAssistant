"""Update entities for Tronbyt stable and beta device firmware."""

from __future__ import annotations

from typing import Any

from homeassistant.components.update import (
    UpdateDeviceClass,
    UpdateEntity,
    UpdateEntityFeature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import TronbytConfigEntry, TronbytCoordinator
from .entity import TronbytEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TronbytConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Tronbyt firmware update entities with dynamic discovery."""
    coordinator = entry.runtime_data
    known_devices: set[str] = set()

    @callback
    def _async_add_new_entities() -> None:
        if not coordinator.data:
            return
        new_entities: list[TronbytFirmwareUpdateEntity] = []
        for device_id, device in coordinator.data.items():
            if device_id in known_devices or device.get("firmware") is None:
                continue
            known_devices.add(device_id)
            new_entities.append(
                TronbytFirmwareUpdateEntity(coordinator, device_id, beta=False)
            )
            new_entities.append(
                TronbytFirmwareUpdateEntity(coordinator, device_id, beta=True)
            )
        if new_entities:
            async_add_entities(new_entities)

    _async_add_new_entities()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_entities))


class TronbytFirmwareUpdateEntity(TronbytEntity, UpdateEntity):
    """Update entity exposing firmware version, release info, and OTA trigger."""

    _attr_device_class = UpdateDeviceClass.FIRMWARE

    def __init__(
        self,
        coordinator: TronbytCoordinator,
        device_id: str,
        *,
        beta: bool = False,
    ) -> None:
        super().__init__(coordinator, device_id)
        self._beta = beta
        if beta:
            self._attr_unique_id = f"tronbyt-firmware-beta-{device_id}"
            self._attr_translation_key = "beta_firmware"
            self._attr_entity_registry_enabled_default = False
        else:
            self._attr_unique_id = f"tronbyt-firmware-{device_id}"
            self._attr_translation_key = "firmware"
            self._attr_entity_registry_enabled_default = True

    def _firmware(self) -> dict[str, Any] | None:
        device = self._device()
        if device is None:
            return None
        firmware = device.get("firmware")
        return firmware if isinstance(firmware, dict) else None

    @property
    def available(self) -> bool:
        """Return True if coordinator succeeded and firmware metadata is present."""
        return super().available and self._firmware() is not None

    @property
    def installed_version(self) -> str | None:
        """Return currently installed firmware version."""
        fw = self._firmware()
        if fw and fw.get("installed_version"):
            return str(fw["installed_version"])
        device = self._device()
        if device is None:
            return None
        version = (device.get("info") or {}).get("firmware_version")
        return str(version) if version else None

    @property
    def latest_version(self) -> str | None:
        """Return latest available firmware version for this channel."""
        fw = self._firmware()
        if not fw:
            return None
        if self._beta:
            latest_beta = fw.get("latest_beta_version")
            return str(latest_beta) if latest_beta else self.installed_version
        latest = fw.get("latest_version")
        return str(latest) if latest else None

    @property
    def in_progress(self) -> bool:
        """Return True while an OTA update is pending on the device."""
        fw = self._firmware()
        return bool(fw.get("pending_update", False)) if fw else False

    @property
    def release_url(self) -> str | None:
        """Return the release notes URL for this firmware channel."""
        fw = self._firmware()
        if not fw:
            return None
        url = fw.get("beta_release_url") if self._beta else fw.get("release_url")
        return str(url) if url else None

    @property
    def supported_features(self) -> UpdateEntityFeature:
        """Advertise OTA install features only on OTA-capable devices."""
        features = UpdateEntityFeature.RELEASE_NOTES
        fw = self._firmware()
        if fw and fw.get("ota_supported"):
            features |= (
                UpdateEntityFeature.INSTALL | UpdateEntityFeature.SPECIFIC_VERSION
            )
        return features

    def version_is_newer(self, latest_version: str, installed_version: str) -> bool:
        """Delegate semver comparison to the server-computed availability flag."""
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
        """Fetch cached markdown release notes lazily from the server."""
        fw = self._firmware()
        if not fw:
            return None
        target_version = (
            fw.get("latest_beta_version") if self._beta else fw.get("latest_version")
        )
        if not target_version:
            return None
        notes = await self.coordinator.async_get_firmware_release_notes(
            self._device_id, str(target_version)
        )
        if not isinstance(notes, dict):
            return None
        body = notes.get("body")
        return body if isinstance(body, str) and body else None

    async def async_install(
        self, version: str | None, backup: bool, **kwargs: Any
    ) -> None:
        """Trigger an OTA firmware update for the device."""
        fw = self._firmware() or {}
        target_version = version
        if self._beta and target_version is None:
            beta_version = fw.get("latest_beta_version")
            if not beta_version:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="no_beta_firmware_available",
                )
            target_version = str(beta_version)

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
            self._device_id, version=target_version, force=force
        )
