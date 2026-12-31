"""Base entity for TronbytAssistant."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import TronbytCoordinator
from .device import build_device_info


class TronbytEntity(CoordinatorEntity[TronbytCoordinator]):
    """Base entity backed by a TronbytCoordinator."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: TronbytCoordinator, device_id: str) -> None:
        super().__init__(coordinator)
        self._device_id = device_id

    def _device(self) -> dict[str, Any] | None:
        """Return the normalized device payload for this entity in O(1)."""
        if not self.coordinator.data:
            return None
        return self.coordinator.data.get(self._device_id)

    @property
    def available(self) -> bool:
        """Return True if the coordinator succeeded and the device still exists."""
        return super().available and self._device() is not None

    @property
    def device_info(self) -> DeviceInfo:
        """Return Home Assistant device metadata for this Tronbyt device."""
        return build_device_info(self._device(), self._device_id)
