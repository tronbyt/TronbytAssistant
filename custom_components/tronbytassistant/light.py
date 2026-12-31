"""Light entities for Tronbyt display brightness controls."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import logging
from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    LightEntity,
    LightEntityDescription,
)
from homeassistant.components.light.const import ColorMode
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .coordinator import TronbytConfigEntry, TronbytCoordinator
from .entity import TronbytEntity

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0

BRIGHTNESS_MAX = 255
BRIGHTNESS_MIN = 0
BRIGHTNESS_API_MAX = 100


def _value_from_device(device: Mapping[str, Any], path: tuple[str, ...]) -> int | None:
    current: Any = device
    for key in path:
        if not isinstance(current, Mapping):
            return None
        current = current.get(key)
        if current is None:
            return None
    try:
        return int(current)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True, kw_only=True)
class TronbytLightDescription(LightEntityDescription):
    """Describe a Tronbyt brightness light entity."""

    value_path: tuple[str, ...]
    patch_key: str
    default_on: int = BRIGHTNESS_MAX
    entity_category: EntityCategory | None = EntityCategory.CONFIG


LIGHT_DESCRIPTIONS: tuple[TronbytLightDescription, ...] = (
    TronbytLightDescription(
        key="brightness",
        translation_key="brightness",
        value_path=("brightness",),
        patch_key="brightness",
    ),
    TronbytLightDescription(
        key="night_mode_brightness",
        translation_key="night_mode_brightness",
        value_path=("night_mode", "brightness"),
        patch_key="nightModeBrightness",
        default_on=128,
    ),
    TronbytLightDescription(
        key="dim_mode_brightness",
        translation_key="dim_mode_brightness",
        value_path=("dim_mode", "brightness"),
        patch_key="dimModeBrightness",
        default_on=128,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TronbytConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Tronbyt light entities with dynamic device discovery."""
    coordinator = entry.runtime_data
    known_devices: set[str] = set()

    @callback
    def _async_add_new_entities() -> None:
        if not coordinator.data:
            return
        new_entities: list[TronbytLight] = []
        for device_id in coordinator.data:
            if device_id in known_devices:
                continue
            known_devices.add(device_id)
            for description in LIGHT_DESCRIPTIONS:
                new_entities.append(TronbytLight(coordinator, device_id, description))
        if new_entities:
            async_add_entities(new_entities)

    _async_add_new_entities()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_entities))


class TronbytLight(TronbytEntity, LightEntity, RestoreEntity):
    """Brightness light bound to a Tronbyt device attribute."""

    entity_description: TronbytLightDescription
    _attr_color_mode = ColorMode.BRIGHTNESS

    def __init__(
        self,
        coordinator: TronbytCoordinator,
        device_id: str,
        description: TronbytLightDescription,
    ) -> None:
        super().__init__(coordinator, device_id)
        self.entity_description = description
        self._attr_unique_id = f"tronbyt-{description.key}-{device_id}"
        self._attr_supported_color_modes = {ColorMode.BRIGHTNESS}
        self._last_brightness: int | None = None

    async def async_added_to_hass(self) -> None:
        """Restore last non-zero brightness across Home Assistant restarts."""
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state:
            stored = last_state.attributes.get("last_brightness")
            if stored is None:
                stored = last_state.attributes.get(ATTR_BRIGHTNESS)
            if stored is not None:
                try:
                    self._last_brightness = int(stored)
                except (TypeError, ValueError):
                    _LOGGER.debug(
                        "Ignoring invalid restored brightness for %s: %r",
                        self.entity_id,
                        stored,
                    )
        current = self.brightness
        if current:
            self._last_brightness = current

    @callback
    def _handle_coordinator_update(self) -> None:
        current = self.brightness
        if current:
            self._last_brightness = current
        super()._handle_coordinator_update()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose last non-zero brightness for state restoration."""
        if self._last_brightness is not None:
            return {"last_brightness": self._last_brightness}
        return {}

    @property
    def brightness(self) -> int | None:
        """Return current brightness mapped from 0..100 to 0..255."""
        device = self._device()
        if not device:
            return None
        value = _value_from_device(device, self.entity_description.value_path)
        if value is None:
            return None
        clamped = max(0, min(BRIGHTNESS_API_MAX, value))
        return round((clamped / BRIGHTNESS_API_MAX) * BRIGHTNESS_MAX)

    @property
    def is_on(self) -> bool | None:
        """Return True if brightness is greater than zero."""
        value = self.brightness
        if value is None:
            return None
        return value > 0

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on or set brightness on the Tronbyt device."""
        if ATTR_BRIGHTNESS in kwargs:
            brightness = int(kwargs[ATTR_BRIGHTNESS])
        else:
            brightness = self.brightness or 0
            if not brightness:
                brightness = self._last_brightness or self.entity_description.default_on

        brightness = max(BRIGHTNESS_MIN, min(BRIGHTNESS_MAX, brightness))
        if brightness == 0:
            api_value = 0
        else:
            api_value = max(
                1, round((brightness / BRIGHTNESS_MAX) * BRIGHTNESS_API_MAX)
            )

        await self.coordinator.async_patch_device(
            self._device_id,
            {self.entity_description.patch_key: api_value},
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off the light by setting brightness to 0."""
        await self.coordinator.async_patch_device(
            self._device_id,
            {self.entity_description.patch_key: 0},
        )
