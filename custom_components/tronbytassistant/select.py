"""Select entities for Tronbyt installations and firmware configuration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import TronbytConfigEntry, TronbytCoordinator
from .entity import TronbytEntity

PARALLEL_UPDATES = 0

NONE_OPTION = "none"


@dataclass(frozen=True, kw_only=True)
class TronbytSelectDescription(SelectEntityDescription):
    """Describe a Tronbyt installation selector entity."""

    value_fn: Callable[[dict[str, Any]], str | None]
    patch_key: str
    allow_none: bool = True
    entity_category: EntityCategory | None = EntityCategory.CONFIG


SELECT_DESCRIPTIONS: tuple[TronbytSelectDescription, ...] = (
    TronbytSelectDescription(
        key="night_mode_app",
        translation_key="night_mode_app",
        value_fn=lambda device: (device.get("night_mode") or {}).get("app"),
        patch_key="nightModeApp",
    ),
    TronbytSelectDescription(
        key="pinned_app",
        translation_key="pinned_app",
        value_fn=lambda device: device.get("pinned_app"),
        patch_key="pinnedApp",
    ),
)


@dataclass(frozen=True, kw_only=True)
class TronbytConfigSelectDescription(SelectEntityDescription):
    """Describe a Tronbyt enum firmware configuration selector."""

    value_fn: Callable[[dict[str, Any]], int | None]
    patch_key: str
    option_values: dict[str, int]
    entity_category: EntityCategory | None = EntityCategory.CONFIG


CONFIG_SELECT_DESCRIPTIONS: tuple[TronbytConfigSelectDescription, ...] = (
    TronbytConfigSelectDescription(
        key="wifi_power_save",
        translation_key="wifi_power_save",
        options=["off", "min", "max"],
        value_fn=lambda device: (device.get("info") or {}).get("wifi_power_save"),
        patch_key="wifiPowerSave",
        option_values={"off": 0, "min": 1, "max": 2},
        entity_registry_enabled_default=False,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TronbytConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Tronbyt select entities with dynamic device discovery."""
    coordinator = entry.runtime_data
    known_devices: set[str] = set()

    @callback
    def _async_add_new_entities() -> None:
        if not coordinator.data:
            return
        new_entities: list[SelectEntity] = []
        for device_id in coordinator.data:
            if device_id in known_devices:
                continue
            known_devices.add(device_id)
            for description in SELECT_DESCRIPTIONS:
                new_entities.append(TronbytSelect(coordinator, device_id, description))
            for config_desc in CONFIG_SELECT_DESCRIPTIONS:
                new_entities.append(
                    TronbytConfigSelect(coordinator, device_id, config_desc)
                )
        if new_entities:
            async_add_entities(new_entities)

    _async_add_new_entities()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_entities))


def _format_installation_option(install: dict[str, Any]) -> tuple[str, str] | None:
    """Return (display_label, install_id) for an installation dict."""
    install_id = install.get("id")
    if not install_id:
        return None
    install_id_str = str(install_id)
    app_id = install.get("appID") or ""
    label = f"{app_id}-{install_id_str}" if app_id else install_id_str
    return label, install_id_str


class TronbytSelect(TronbytEntity, SelectEntity):
    """Select entity exposing Tronbyt device installations."""

    entity_description: TronbytSelectDescription

    def __init__(
        self,
        coordinator: TronbytCoordinator,
        device_id: str,
        description: TronbytSelectDescription,
    ) -> None:
        super().__init__(coordinator, device_id)
        self.entity_description = description
        self._attr_unique_id = f"tronbyt-{description.key}-{device_id}"

    def _option_map(self) -> dict[str, str]:
        """Build a mapping of display label -> installation ID."""
        device = self._device()
        if not device:
            return {}
        seen: set[str] = set()
        mapping: dict[str, str] = {}
        for install in device.get("installations") or []:
            formatted = _format_installation_option(install)
            if formatted is None:
                continue
            label, install_id = formatted
            if install_id in seen:
                continue
            seen.add(install_id)
            mapping[label] = install_id
        return mapping

    @property
    def options(self) -> list[str]:
        """Return sorted installation labels, prefixed with 'none' if allowed."""
        labels = sorted(self._option_map())
        if self.entity_description.allow_none:
            return [NONE_OPTION, *labels]
        return labels

    @property
    def current_option(self) -> str | None:
        """Return the active installation label or 'none'."""
        device = self._device()
        if not device:
            return None
        value = self._normalize_value(self.entity_description.value_fn(device))
        if value is None:
            return NONE_OPTION if self.entity_description.allow_none else None
        for install in device.get("installations") or []:
            formatted = _format_installation_option(install)
            if formatted is None:
                continue
            label, install_id = formatted
            if install_id == value or install.get("appID") == value:
                return label
        return value

    async def async_select_option(self, option: str) -> None:
        """Select an installation option and patch the device."""
        if option == NONE_OPTION and self.entity_description.allow_none:
            payload_value = ""
        else:
            option_map = self._option_map()
            payload_value = option_map.get(option, option.rsplit("-", 1)[-1].strip())
        await self.coordinator.async_patch_device(
            self._device_id,
            {self.entity_description.patch_key: payload_value},
        )

    @staticmethod
    def _normalize_value(value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed or trimmed.lower() == NONE_OPTION:
            return None
        return trimmed


class TronbytConfigSelect(TronbytEntity, SelectEntity):
    """Select entity for Tronbyt enum firmware settings."""

    entity_description: TronbytConfigSelectDescription

    def __init__(
        self,
        coordinator: TronbytCoordinator,
        device_id: str,
        description: TronbytConfigSelectDescription,
    ) -> None:
        super().__init__(coordinator, device_id)
        self.entity_description = description
        self._attr_unique_id = f"tronbyt-{description.key}-{device_id}"

    @property
    def current_option(self) -> str | None:
        """Return the option key matching the device's integer value."""
        device = self._device()
        if not device:
            return None
        current_val = self.entity_description.value_fn(device)
        for label, val in self.entity_description.option_values.items():
            if val == current_val:
                return label
        return None

    async def async_select_option(self, option: str) -> None:
        """Send the integer value for the chosen option to firmware settings."""
        value = self.entity_description.option_values.get(option)
        if value is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_select_option",
                translation_placeholders={"option": option},
            )
        await self.coordinator.async_update_firmware_settings(
            self._device_id,
            {self.entity_description.patch_key: value},
        )
