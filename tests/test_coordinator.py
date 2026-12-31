"""Tests for TronbytCoordinator polling, mutations, error handling, and pruning."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import UpdateFailed
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tronbytassistant.api import (
    TronbytApiError,
    TronbytAuthError,
    TronbytConnectionError,
    TronbytForbiddenError,
)
from custom_components.tronbytassistant.const import (
    CONF_API_URL,
    CONF_TOKEN,
    CONF_VERIFY_SSL,
    DOMAIN,
)
from custom_components.tronbytassistant.coordinator import TronbytCoordinator


def _make_coordinator(
    hass: HomeAssistant,
    *,
    entry: MockConfigEntry | None = None,
) -> tuple[TronbytCoordinator, MagicMock]:
    client = MagicMock()
    client.async_get_devices = AsyncMock()
    client.async_get_installations = AsyncMock(return_value=[])
    client.async_patch_device = AsyncMock()
    client.async_patch_installation = AsyncMock()
    client.async_reboot_device = AsyncMock()
    client.async_trigger_ota = AsyncMock()
    client.async_get_firmware_release_notes = AsyncMock()
    client.async_update_firmware_settings = AsyncMock()
    coordinator = TronbytCoordinator(hass, client, entry)
    return coordinator, client


@pytest.mark.asyncio
async def test_coordinator_fetches_devices_with_installations(
    hass: HomeAssistant,
) -> None:
    """Coordinator normalizes devices into an ID-keyed dict with installations."""
    coordinator, client = _make_coordinator(hass)
    client.async_get_devices.return_value = [
        {
            "id": "dev1",
            "displayName": "Living Room",
            "type": "Model X",
            "notes": "Upstairs",
            "intervalSec": 120,
            "brightness": 80,
            "nightMode": {
                "enabled": True,
                "app": "123",
                "startTime": "21:00",
                "endTime": "06:00",
                "brightness": 20,
            },
            "dimMode": {"startTime": "07:00", "brightness": 10},
            "pinnedApp": "123",
            "autoDim": False,
            "info": {
                "firmwareVersion": "v1.0.0",
                "firmwareType": "ESP32",
                "protocolVersion": 1,
                "protocolType": "WS",
                "macAddress": "aa:bb:cc:dd:ee:ff",
            },
        },
        {"displayName": "Missing ID"},
    ]
    client.async_get_installations.return_value = [{"id": "inst1", "enabled": True}]

    data = await coordinator._async_update_data()

    assert list(data.keys()) == ["dev1"]
    device = data["dev1"]
    assert device["name"] == "Living Room"
    assert device["interval"] == 120
    assert device["night_mode"]["app"] == "123"
    assert device["installations"] == [{"id": "inst1", "enabled": True}]
    assert device["info"]["firmware_version"] == "v1.0.0"
    assert device["info"]["mac_address"] == "aa:bb:cc:dd:ee:ff"
    client.async_get_installations.assert_awaited_once_with("dev1")


@pytest.mark.asyncio
async def test_coordinator_raises_auth_failed_and_update_failed(
    hass: HomeAssistant,
) -> None:
    """401 raises ConfigEntryAuthFailed; network/empty errors raise UpdateFailed."""
    coordinator, client = _make_coordinator(hass)

    client.async_get_devices.side_effect = TronbytAuthError("bad key")
    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()

    client.async_get_devices.side_effect = TronbytConnectionError("offline")
    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()

    client.async_get_devices.side_effect = None
    client.async_get_devices.return_value = []
    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()

    # Auth error while fetching installations also triggers reauth
    client.async_get_devices.return_value = [{"id": "dev1", "displayName": "Room"}]
    client.async_get_installations.side_effect = TronbytAuthError("expired")
    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()

    # Non-auth installation failure logs warning and degrades to empty list
    client.async_get_installations.side_effect = TronbytApiError(500, "boom")
    data = await coordinator._async_update_data()
    assert data["dev1"]["installations"] == []


@pytest.mark.asyncio
async def test_coordinator_prunes_stale_devices(hass: HomeAssistant) -> None:
    """Devices removed from Tronbyt server should be pruned from device registry."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_API_URL: "https://api.example",
            CONF_TOKEN: "token",
            CONF_VERIFY_SSL: True,
        },
    )
    entry.add_to_hass(hass)

    dev_reg = dr.async_get(hass)
    dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "dev1")},
        name="Active",
    )
    dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "dev_removed")},
        name="Removed",
    )

    coordinator, client = _make_coordinator(hass, entry=entry)
    client.async_get_devices.return_value = [{"id": "dev1", "displayName": "Active"}]

    await coordinator._async_update_data()

    assert dev_reg.async_get_device(identifiers={(DOMAIN, "dev1")}) is not None
    assert dev_reg.async_get_device(identifiers={(DOMAIN, "dev_removed")}) is None


@pytest.mark.asyncio
async def test_coordinator_normalizes_firmware_status(hass: HomeAssistant) -> None:
    """Coordinator normalizes server-computed firmware status when present."""
    coordinator, client = _make_coordinator(hass)
    client.async_get_devices.return_value = [
        {
            "id": "dev1",
            "displayName": "Living Room",
            "info": {"firmwareVersion": "1.7.4", "firmwareType": "ESP32"},
            "firmware": {
                "otaSupported": True,
                "installedVersion": "v1.7.4",
                "latestVersion": "v1.7.5",
                "updateAvailable": True,
                "latestBetaVersion": "v1.8.0-beta.1",
                "betaUpdateAvailable": True,
                "betaReleaseUrl": "https://github.com/tronbyt/firmware-esp32/releases/tag/v1.8.0-beta.1",
                "pendingUpdate": False,
                "releaseUrl": "https://github.com/tronbyt/firmware-esp32/releases/tag/v1.7.5",
            },
        },
        {"id": "dev2", "displayName": "Other"},
    ]

    data = await coordinator._async_update_data()

    assert data["dev1"]["firmware"] == {
        "ota_supported": True,
        "installed_version": "v1.7.4",
        "latest_version": "v1.7.5",
        "update_available": True,
        "latest_beta_version": "v1.8.0-beta.1",
        "beta_update_available": True,
        "beta_release_url": "https://github.com/tronbyt/firmware-esp32/releases/tag/v1.8.0-beta.1",
        "pending_update": False,
        "release_url": "https://github.com/tronbyt/firmware-esp32/releases/tag/v1.7.5",
    }
    assert data["dev2"]["firmware"] is None


@pytest.mark.asyncio
async def test_async_patch_device_reuses_installations(hass: HomeAssistant) -> None:
    """Patching a device merges immediately without re-fetching installations."""
    coordinator, client = _make_coordinator(hass)
    client.async_patch_device.return_value = {
        "id": "dev1",
        "displayName": "Living Room",
        "type": "Model X",
        "notes": "Updated note",
        "intervalSec": 60,
        "brightness": 90,
        "nightMode": {"enabled": True, "app": "999", "startTime": "20:00"},
        "dimMode": {"startTime": "07:00", "brightness": 12},
        "pinnedApp": "999",
        "info": {"firmwareVersion": "2.0.0"},
    }
    coordinator.data = {
        "dev1": {
            "id": "dev1",
            "name": "Living Room",
            "brightness": 80,
            "installations": [{"id": "inst1", "enabled": True}],
        }
    }
    coordinator.async_set_updated_data = MagicMock()

    await coordinator.async_patch_device("dev1", {"brightness": 90})

    client.async_patch_device.assert_awaited_once_with("dev1", {"brightness": 90})
    client.async_get_installations.assert_not_awaited()
    assert coordinator.data["dev1"]["brightness"] == 90
    assert coordinator.data["dev1"]["installations"] == [
        {"id": "inst1", "enabled": True}
    ]
    coordinator.async_set_updated_data.assert_called_once_with(coordinator.data)

    client.async_patch_device.side_effect = TronbytApiError(400, "bad")
    with pytest.raises(HomeAssistantError):
        await coordinator.async_patch_device("dev1", {"brightness": 90})


@pytest.mark.asyncio
async def test_async_patch_installation_and_merge_helpers(hass: HomeAssistant) -> None:
    """Installation patch updates or appends in place and wraps errors."""
    coordinator, client = _make_coordinator(hass)
    coordinator.data = {
        "dev1": {
            "id": "dev1",
            "installations": [{"id": "inst1", "enabled": False}],
        }
    }
    coordinator.async_set_updated_data = MagicMock()

    client.async_patch_installation.return_value = {"id": "inst1", "enabled": True}
    await coordinator.async_patch_installation("dev1", "inst1", {"enabled": True})
    assert coordinator.data["dev1"]["installations"][0]["enabled"] is True

    client.async_patch_installation.return_value = {"id": "inst2", "enabled": True}
    await coordinator.async_patch_installation("dev1", "inst2", {"enabled": True})
    assert len(coordinator.data["dev1"]["installations"]) == 2

    # Missing id or missing device are safe no-ops
    coordinator._merge_installation_update("dev1", {})
    coordinator._merge_installation_update("missing", {"id": "x"})
    coordinator._merge_device_update("missing", {}, [])

    client.async_patch_installation.side_effect = TronbytApiError(500, "err")
    with pytest.raises(HomeAssistantError):
        await coordinator.async_patch_installation("dev1", "inst1", {"enabled": False})


@pytest.mark.asyncio
async def test_reboot_and_firmware_settings(hass: HomeAssistant) -> None:
    """Verify reboot and firmware settings delegate to client and wrap errors."""
    coordinator, client = _make_coordinator(hass)
    coordinator.async_request_refresh = AsyncMock()

    await coordinator.async_reboot_device("dev1")
    client.async_reboot_device.assert_awaited_once_with("dev1")

    client.async_reboot_device.side_effect = TronbytConnectionError("timeout")
    with pytest.raises(HomeAssistantError):
        await coordinator.async_reboot_device("dev1")

    await coordinator.async_update_firmware_settings("dev1", {"apMode": True})
    client.async_update_firmware_settings.assert_awaited_once_with(
        "dev1", {"apMode": True}
    )
    coordinator.async_request_refresh.assert_awaited_once()

    client.async_update_firmware_settings.side_effect = TronbytApiError(500, "fail")
    with pytest.raises(HomeAssistantError):
        await coordinator.async_update_firmware_settings("dev1", {"apMode": True})


@pytest.mark.asyncio
async def test_ota_and_release_notes(hass: HomeAssistant) -> None:
    """Verify OTA trigger, 403 error key, and release notes fallback."""
    coordinator, client = _make_coordinator(hass)
    coordinator.async_request_refresh = AsyncMock()

    await coordinator.async_trigger_ota("dev1")
    await coordinator.async_trigger_ota("dev1", version="v1.7.3", force=True)
    assert client.async_trigger_ota.await_count == 2
    assert coordinator.async_request_refresh.await_count == 2

    coordinator.async_request_refresh.reset_mock()
    client.async_trigger_ota.side_effect = TronbytForbiddenError("forbidden")
    with pytest.raises(HomeAssistantError) as exc_info:
        await coordinator.async_trigger_ota("dev1")
    assert exc_info.value.translation_key == "ota_requires_user_api_key"
    coordinator.async_request_refresh.assert_not_awaited()

    client.async_trigger_ota.side_effect = TronbytApiError(409, "pending")
    with pytest.raises(HomeAssistantError) as exc_info:
        await coordinator.async_trigger_ota("dev1")
    assert exc_info.value.translation_key == "ota_failed"

    client.async_get_firmware_release_notes.return_value = {"body": "Changelog"}
    assert await coordinator.async_get_firmware_release_notes("dev1", "v1.7.5") == {
        "body": "Changelog"
    }

    client.async_get_firmware_release_notes.side_effect = TronbytConnectionError("down")
    assert await coordinator.async_get_firmware_release_notes("dev1", "v1.7.5") is None
