"""Number entities for Tronbyt device configuration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import TronbytConfigEntry, TronbytCoordinator
from .entity import TronbytEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class TronbytNumberDescription(NumberEntityDescription):
    """Describe a Tronbyt numeric configuration entity."""

    value_fn: Callable[[dict[str, Any]], float | None]
    patch_key: str


NUMBER_DESCRIPTIONS: tuple[TronbytNumberDescription, ...] = (
    TronbytNumberDescription(
        key="interval",
        translation_key="app_cycle_time",
        device_class=NumberDeviceClass.DURATION,
        native_min_value=1,
        native_max_value=3600,
        native_step=1,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        entity_category=EntityCategory.CONFIG,
        value_fn=lambda device: device.get("interval"),
        patch_key="intervalSec",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TronbytConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Tronbyt number entities with dynamic device discovery."""
    coordinator = entry.runtime_data
    known_devices: set[str] = set()

    @callback
    def _async_add_new_entities() -> None:
        if not coordinator.data:
            return
        new_entities: list[TronbytNumber] = []
        for device_id in coordinator.data:
            if device_id in known_devices:
                continue
            known_devices.add(device_id)
            for description in NUMBER_DESCRIPTIONS:
                new_entities.append(TronbytNumber(coordinator, device_id, description))
        if new_entities:
            async_add_entities(new_entities)

    _async_add_new_entities()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_entities))


class TronbytNumber(TronbytEntity, NumberEntity):
    """Configurable numeric value backed by the Tronbyt API."""

    entity_description: TronbytNumberDescription
    _attr_mode = NumberMode.BOX

    def __init__(
        self,
        coordinator: TronbytCoordinator,
        device_id: str,
        description: TronbytNumberDescription,
    ) -> None:
        super().__init__(coordinator, device_id)
        self.entity_description = description
        self._attr_unique_id = f"tronbyt-{description.key}-{device_id}"

    @property
    def native_value(self) -> float | None:
        """Return the current integer value from coordinator state."""
        device = self._device()
        if not device:
            return None
        value = self.entity_description.value_fn(device)
        if value is None:
            return None
        return round(value)

    async def async_set_native_value(self, value: float) -> None:
        """Clamp and patch the numeric setting on the Tronbyt device."""
        min_val = self.native_min_value
        max_val = self.native_max_value
        clamped = max(min_val, min(max_val, value))
        await self.coordinator.async_patch_device(
            self._device_id,
            {self.entity_description.patch_key: int(clamped)},
        )
