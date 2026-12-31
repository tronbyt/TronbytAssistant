"""Text entities for Tronbyt device firmware configuration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.text import TextEntity, TextEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import TronbytConfigEntry, TronbytCoordinator
from .entity import TronbytEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class TronbytTextDescription(TextEntityDescription):
    """Describe a Tronbyt text firmware configuration entity."""

    value_fn: Callable[[dict[str, Any]], str | None]
    patch_key: str
    entity_category: EntityCategory | None = EntityCategory.CONFIG


TEXT_DESCRIPTIONS: tuple[TronbytTextDescription, ...] = (
    TronbytTextDescription(
        key="ssid",
        translation_key="ssid",
        value_fn=lambda device: (device.get("info") or {}).get("ssid"),
        patch_key="ssid",
        entity_registry_enabled_default=False,
    ),
    TronbytTextDescription(
        key="image_url",
        translation_key="image_url",
        value_fn=lambda device: (device.get("info") or {}).get("image_url"),
        patch_key="imageUrl",
        entity_registry_enabled_default=False,
    ),
    TronbytTextDescription(
        key="hostname",
        translation_key="hostname",
        value_fn=lambda device: (device.get("info") or {}).get("hostname"),
        patch_key="hostname",
        entity_registry_enabled_default=False,
    ),
    TronbytTextDescription(
        key="sntp_server",
        translation_key="sntp_server",
        value_fn=lambda device: (device.get("info") or {}).get("sntp_server"),
        patch_key="sntpServer",
        entity_registry_enabled_default=False,
    ),
    TronbytTextDescription(
        key="syslog_addr",
        translation_key="syslog_addr",
        value_fn=lambda device: (device.get("info") or {}).get("syslog_addr"),
        patch_key="syslogAddr",
        entity_registry_enabled_default=False,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TronbytConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Tronbyt text entities with dynamic device discovery."""
    coordinator = entry.runtime_data
    known_devices: set[str] = set()

    @callback
    def _async_add_new_entities() -> None:
        if not coordinator.data:
            return
        new_entities: list[TronbytText] = []
        for device_id in coordinator.data:
            if device_id in known_devices:
                continue
            known_devices.add(device_id)
            for description in TEXT_DESCRIPTIONS:
                new_entities.append(TronbytText(coordinator, device_id, description))
        if new_entities:
            async_add_entities(new_entities)

    _async_add_new_entities()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_entities))


class TronbytText(TronbytEntity, TextEntity):
    """Configurable text value backed by Tronbyt firmware settings."""

    entity_description: TronbytTextDescription

    def __init__(
        self,
        coordinator: TronbytCoordinator,
        device_id: str,
        description: TronbytTextDescription,
    ) -> None:
        super().__init__(coordinator, device_id)
        self.entity_description = description
        self._attr_unique_id = f"tronbyt-{description.key}-{device_id}"

    @property
    def native_value(self) -> str | None:
        """Return the current text value from coordinator state."""
        device = self._device()
        if not device:
            return None
        return self.entity_description.value_fn(device)

    async def async_set_value(self, value: str) -> None:
        """Update the firmware setting on the Tronbyt device."""
        await self.coordinator.async_update_firmware_settings(
            self._device_id,
            {self.entity_description.patch_key: value},
        )
