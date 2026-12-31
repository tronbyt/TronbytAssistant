"""Time entities for Tronbyt night mode and dim mode schedules."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import time
from typing import Any

from homeassistant.components.time import TimeEntity, TimeEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import TronbytConfigEntry, TronbytCoordinator
from .entity import TronbytEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class TronbytTimeDescription(TimeEntityDescription):
    """Describe a Tronbyt schedule time entity."""

    value_fn: Callable[[dict[str, Any]], str | None]
    patch_key: str
    entity_category: EntityCategory | None = EntityCategory.CONFIG


TIME_DESCRIPTIONS: tuple[TronbytTimeDescription, ...] = (
    TronbytTimeDescription(
        key="night_mode_start",
        translation_key="night_mode_start",
        value_fn=lambda device: (device.get("night_mode") or {}).get("start"),
        patch_key="nightModeStartTime",
    ),
    TronbytTimeDescription(
        key="night_mode_end",
        translation_key="night_mode_end",
        value_fn=lambda device: (device.get("night_mode") or {}).get("end"),
        patch_key="nightModeEndTime",
    ),
    TronbytTimeDescription(
        key="dim_mode_start",
        translation_key="dim_mode_start",
        value_fn=lambda device: (device.get("dim_mode") or {}).get("start"),
        patch_key="dimModeStartTime",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TronbytConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Tronbyt time entities with dynamic device discovery."""
    coordinator = entry.runtime_data
    known_devices: set[str] = set()

    @callback
    def _async_add_new_entities() -> None:
        if not coordinator.data:
            return
        new_entities: list[TronbytTime] = []
        for device_id in coordinator.data:
            if device_id in known_devices:
                continue
            known_devices.add(device_id)
            for description in TIME_DESCRIPTIONS:
                new_entities.append(TronbytTime(coordinator, device_id, description))
        if new_entities:
            async_add_entities(new_entities)

    _async_add_new_entities()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_entities))


class TronbytTime(TronbytEntity, TimeEntity):
    """Time configuration for Tronbyt schedules."""

    entity_description: TronbytTimeDescription

    def __init__(
        self,
        coordinator: TronbytCoordinator,
        device_id: str,
        description: TronbytTimeDescription,
    ) -> None:
        super().__init__(coordinator, device_id)
        self.entity_description = description
        self._attr_unique_id = f"tronbyt-{description.key}-{device_id}"

    @property
    def native_value(self) -> time | None:
        """Parse HH:MM or HH:MM:SS into a datetime.time."""
        device = self._device()
        if not device:
            return None
        raw = self.entity_description.value_fn(device)
        if not raw:
            return None
        try:
            parts = raw.split(":")
            if len(parts) == 2:
                return time(int(parts[0]), int(parts[1]), 0)
            if len(parts) == 3:
                return time(int(parts[0]), int(parts[1]), int(parts[2]))
            return None
        except (ValueError, TypeError):
            return None

    async def async_set_value(self, value: time | None) -> None:
        """Send formatted HH:MM (or empty string to clear) to the device."""
        payload_value = "" if value is None else value.strftime("%H:%M")
        await self.coordinator.async_patch_device(
            self._device_id,
            {self.entity_description.patch_key: payload_value},
        )
