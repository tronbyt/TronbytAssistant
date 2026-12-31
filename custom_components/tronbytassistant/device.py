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

    device_info = DeviceInfo(
        identifiers={(DOMAIN, device_id)},
        name=device.get("name") or device_id,
        manufacturer="Tronbyt",
        model=device.get("type") or "Display",
    )

    firmware = info.get("firmware_version")
    if firmware:
        device_info["sw_version"] = str(firmware)

    hardware = info.get("firmware_type")
    if hardware:
        device_info["hw_version"] = str(hardware)

    mac_address = info.get("mac_address")
    if mac_address:
        device_info["connections"] = {
            (CONNECTION_NETWORK_MAC, str(mac_address).lower()),
        }

    return device_info
