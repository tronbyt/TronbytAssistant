"""Device registry helpers for TronbytAssistant."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo

from .const import DOMAIN


def build_device_info(
    device: dict[str, Any] | None,
    device_id: str,
) -> DeviceInfo:
    """Return a Home Assistant DeviceInfo payload for a Tronbyt device."""
    device = device or {}
    info = device.get("info") or {}

    firmware = info.get("firmware_version")
    hardware = info.get("firmware_type")
    mac_address = info.get("mac_address")

    return DeviceInfo(
        identifiers={(DOMAIN, device_id)},
        name=device.get("name") or device_id,
        manufacturer="Tronbyt",
        model=device.get("type") or "Display",
        sw_version=str(firmware) if firmware else None,
        hw_version=str(hardware) if hardware else None,
        connections=(
            {(CONNECTION_NETWORK_MAC, str(mac_address).lower())}
            if mac_address
            else set()
        ),
    )
