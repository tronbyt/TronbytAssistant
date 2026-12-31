"""Switch entities for Tronbyt night mode, installations, and firmware flags."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import TronbytConfigEntry, TronbytCoordinator
from .entity import TronbytEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class TronbytSwitchDescription(SwitchEntityDescription):
    """Describe a Tronbyt boolean firmware configuration switch."""

    value_fn: Callable[[dict[str, Any]], bool | None]
    patch_key: str
    entity_category: EntityCategory | None = EntityCategory.CONFIG


SWITCH_DESCRIPTIONS: tuple[TronbytSwitchDescription, ...] = (
    TronbytSwitchDescription(
        key="skip_display_version",
        translation_key="skip_display_version",
        value_fn=lambda device: (device.get("info") or {}).get("skip_display_version"),
        patch_key="skipDisplayVersion",
        entity_registry_enabled_default=False,
    ),
    TronbytSwitchDescription(
        key="ap_mode",
        translation_key="ap_mode",
        value_fn=lambda device: (device.get("info") or {}).get("ap_mode"),
        patch_key="apMode",
        entity_registry_enabled_default=False,
    ),
    TronbytSwitchDescription(
        key="prefer_ipv6",
        translation_key="prefer_ipv6",
        value_fn=lambda device: (device.get("info") or {}).get("prefer_ipv6"),
        patch_key="preferIPv6",
        entity_registry_enabled_default=False,
    ),
    TronbytSwitchDescription(
        key="swap_colors",
        translation_key="swap_colors",
        value_fn=lambda device: (device.get("info") or {}).get("swap_colors"),
        patch_key="swapColors",
        entity_registry_enabled_default=False,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TronbytConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Tronbyt switch entities with dynamic device & installation discovery."""
    coordinator = entry.runtime_data
    known_devices: set[str] = set()
    known_installs: set[tuple[str, str]] = set()

    @callback
    def _async_add_new_entities() -> None:
        if not coordinator.data:
            return
        new_entities: list[SwitchEntity] = []
        for device_id, device in coordinator.data.items():
            if device_id not in known_devices:
                known_devices.add(device_id)
                new_entities.append(TronbytNightModeSwitch(coordinator, device_id))
                for description in SWITCH_DESCRIPTIONS:
                    new_entities.append(
                        TronbytFirmwareSwitch(coordinator, device_id, description)
                    )

            for install in device.get("installations") or []:
                install_id = install.get("id")
                if not install_id:
                    continue
                key = (device_id, str(install_id))
                if key in known_installs:
                    continue
                known_installs.add(key)
                new_entities.append(
                    TronbytInstallationSwitch(coordinator, device_id, str(install_id))
                )

        if new_entities:
            async_add_entities(new_entities)

    _async_add_new_entities()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_entities))


class TronbytNightModeSwitch(TronbytEntity, SwitchEntity):
    """Expose the Tronbyt night mode flag as a switch."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "night_mode_switch"

    def __init__(self, coordinator: TronbytCoordinator, device_id: str) -> None:
        super().__init__(coordinator, device_id)
        self._attr_unique_id = f"tronbytnightmode-{device_id}"

    @property
    def is_on(self) -> bool | None:
        """Return whether night mode is currently enabled."""
        device = self._device()
        if not device:
            return None
        night = device.get("night_mode") or {}
        if night.get("enabled") is not None:
            return bool(night.get("enabled"))
        auto_dim = device.get("auto_dim")
        return bool(auto_dim) if auto_dim is not None else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable night mode."""
        await self.coordinator.async_patch_device(
            self._device_id,
            {"nightModeEnabled": True},
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable night mode."""
        await self.coordinator.async_patch_device(
            self._device_id,
            {"nightModeEnabled": False},
        )


class TronbytInstallationSwitch(TronbytEntity, SwitchEntity):
    """Switch to toggle an individual app installation."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_translation_key = "installation_switch"

    def __init__(
        self,
        coordinator: TronbytCoordinator,
        device_id: str,
        installation_id: str,
    ) -> None:
        super().__init__(coordinator, device_id)
        self._install_id = installation_id
        self._attr_unique_id = f"tronbytinstall-{device_id}-{installation_id}"
        self._attr_translation_placeholders = {"label": self._display_label()}

    def _installation(self) -> dict[str, Any] | None:
        device = self._device()
        if not device:
            return None
        for install in device.get("installations") or []:
            if isinstance(install, dict) and install.get("id") == self._install_id:
                return install
        return None

    @property
    def available(self) -> bool:
        """Return True if the coordinator succeeded and the installation exists."""
        return super().available and self._installation() is not None

    @property
    def is_on(self) -> bool | None:
        """Return whether this installation is enabled."""
        install = self._installation()
        if not install:
            return None
        return bool(install.get("enabled"))

    def _display_label(self) -> str:
        install = self._installation()
        if install:
            label = (install.get("appID") or "").strip()
            if label:
                return f"{label}-{self._install_id}"
        return self._install_id

    @callback
    def _handle_coordinator_update(self) -> None:
        self._attr_translation_placeholders = {"label": self._display_label()}
        super()._handle_coordinator_update()

    @property
    def name(self) -> str | None:
        """Fall back to a readable name when entity is instantiated outside HA platform."""
        if getattr(self, "platform_data", None) is None:
            return f"Enable {self._display_label()}"
        result = super().name
        return str(result) if isinstance(result, str) else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable this installation."""
        await self.coordinator.async_patch_installation(
            self._device_id,
            self._install_id,
            {"enabled": True},
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable this installation."""
        await self.coordinator.async_patch_installation(
            self._device_id,
            self._install_id,
            {"enabled": False},
        )


class TronbytFirmwareSwitch(TronbytEntity, SwitchEntity):
    """Switch for Tronbyt boolean firmware settings."""

    entity_description: TronbytSwitchDescription

    def __init__(
        self,
        coordinator: TronbytCoordinator,
        device_id: str,
        description: TronbytSwitchDescription,
    ) -> None:
        super().__init__(coordinator, device_id)
        self.entity_description = description
        self._attr_unique_id = f"tronbyt-{description.key}-{device_id}"

    @property
    def is_on(self) -> bool | None:
        """Return current boolean firmware setting."""
        device = self._device()
        if not device:
            return None
        return self.entity_description.value_fn(device)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable the firmware setting."""
        await self.coordinator.async_update_firmware_settings(
            self._device_id,
            {self.entity_description.patch_key: True},
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable the firmware setting."""
        await self.coordinator.async_update_firmware_settings(
            self._device_id,
            {self.entity_description.patch_key: False},
        )
