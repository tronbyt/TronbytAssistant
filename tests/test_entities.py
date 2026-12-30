from __future__ import annotations

from copy import deepcopy
from datetime import time as time_obj
from typing import Any
from unittest.mock import AsyncMock

import pytest

from homeassistant.components.update import UpdateDeviceClass, UpdateEntityFeature
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC

from custom_components.tronbytassistant import light as light_mod
from custom_components.tronbytassistant import number as number_mod
from custom_components.tronbytassistant import select as select_mod
from custom_components.tronbytassistant import switch as switch_mod
from custom_components.tronbytassistant import time as time_mod
from custom_components.tronbytassistant import button as button_mod
from custom_components.tronbytassistant import text as text_mod
from custom_components.tronbytassistant import update as update_mod
from custom_components.tronbytassistant.__init__ import TronbytCoordinator
from custom_components.tronbytassistant.const import DATA_COORDINATOR, DOMAIN


@pytest.fixture
def device_payload() -> dict[str, Any]:
    """Return a canonical device payload used across entity tests."""
    return {
        "id": "dev1",
        "name": "Living Room",
        "type": "Model X",
        "notes": "Second floor",
        "interval": 90,
        "brightness": 80,
        "night_mode": {
            "enabled": True,
            "app": "477",
            "start": "21:00",
            "end": "06:15",
            "brightness": 25,
        },
        "dim_mode": {"start": "10:00", "brightness": 30},
        "pinned_app": "217",
        "auto_dim": False,
        "info": {
            "firmware_version": "1.2.3",
            "firmware_type": "ESP32",
            "protocol_version": 1,
            "protocol_type": "WS",
            "mac_address": "cc:dd:ee:ff:00:11",
            "ssid": "MyWiFi",
            "wifi_power_save": 1,
            "skip_display_version": True,
            "ap_mode": False,
            "prefer_ipv6": True,
            "swap_colors": False,
            "image_url": "http://img",
            "hostname": "myhost",
            "sntp_server": "pool.ntp.org",
            "syslog_addr": "1.2.3.4",
        },
        "firmware": {
            "ota_supported": True,
            "installed_version": "v1.7.4",
            "latest_version": "v1.7.5",
            "update_available": True,
            "latest_beta_version": "v1.8.0-beta.1",
            "beta_update_available": True,
            "beta_release_url": "https://github.com/tronbyt/firmware-esp32/releases/tag/v1.8.0-beta.1",
            "pending_update": False,
            "release_url": "https://github.com/tronbyt/firmware-esp32/releases/tag/v1.7.5",
        },
        "installations": [
            {"id": "477", "appID": "Custom Clock", "enabled": True},
            {"id": "217", "appID": "Weather", "enabled": False},
            {"id": "999", "appID": None, "enabled": True},
        ],
    }


@pytest.fixture
def coordinator(hass, device_payload: dict[str, Any]) -> TronbytCoordinator:
    """Coordinator instance with seeded device data."""
    coordinator = TronbytCoordinator(hass, "https://api.example", "token", True)
    coordinator.data = [deepcopy(device_payload)]
    return coordinator


def test_value_from_device():
    """Ensure the helper safely drills into nested structures."""
    device = {"a": {"b": {"c": 5}}}
    assert light_mod._value_from_device(device, ["a", "b", "c"]) == 5
    assert light_mod._value_from_device(device, ["a", "missing"]) is None
    assert light_mod._value_from_device(device, ["a", "b", "c", "d"]) is None


@pytest.mark.asyncio
async def test_light_brightness_and_controls(coordinator: TronbytCoordinator):
    """Verify brightness math and PATCH payloads."""
    entity = light_mod.TronbytLight(
        coordinator, "dev1", light_mod.LIGHT_DESCRIPTIONS[0]
    )
    coordinator.async_patch_device = AsyncMock()

    assert entity.unique_id == "tronbyt-brightness-dev1"
    # 80% brightness -> 204 (rounded)
    assert entity.brightness == 204
    assert entity.is_on is True

    await entity.async_turn_on(brightness=64)
    coordinator.async_patch_device.assert_awaited_once_with("dev1", {"brightness": 25})

    coordinator.async_patch_device.reset_mock()
    await entity.async_turn_off()
    coordinator.async_patch_device.assert_awaited_once_with("dev1", {"brightness": 0})


@pytest.mark.asyncio
async def test_light_restores_last_brightness_after_off(
    coordinator: TronbytCoordinator,
):
    """turn_on with no args should restore the last non-zero brightness."""
    entity = light_mod.TronbytLight(
        coordinator, "dev1", light_mod.LIGHT_DESCRIPTIONS[0]
    )
    coordinator.async_patch_device = AsyncMock()
    entity.async_write_ha_state = lambda: None

    entity._handle_coordinator_update()
    assert entity._last_brightness == 204  # 80% in 0-255

    coordinator.data[0]["brightness"] = 0
    entity._handle_coordinator_update()
    assert entity.is_on is False
    assert entity._last_brightness == 204

    await entity.async_turn_on()
    coordinator.async_patch_device.assert_awaited_once_with("dev1", {"brightness": 80})


@pytest.mark.asyncio
async def test_light_falls_back_to_default_when_no_history(
    coordinator: TronbytCoordinator,
):
    """With no cached brightness and device at 0, fall back to default_on."""
    coordinator.data[0]["brightness"] = 0
    entity = light_mod.TronbytLight(
        coordinator, "dev1", light_mod.LIGHT_DESCRIPTIONS[0]
    )
    coordinator.async_patch_device = AsyncMock()

    await entity.async_turn_on()
    coordinator.async_patch_device.assert_awaited_once_with("dev1", {"brightness": 100})


@pytest.mark.asyncio
async def test_night_mode_brightness_defaults(coordinator: TronbytCoordinator):
    """Night mode light should use the default on value if brightness unavailable."""
    data = deepcopy(coordinator.data[0])
    data["night_mode"]["brightness"] = None
    coordinator.data = [data]

    entity = light_mod.TronbytLight(
        coordinator, "dev1", light_mod.LIGHT_DESCRIPTIONS[1]
    )
    coordinator.async_patch_device = AsyncMock()

    assert entity.brightness is None
    await entity.async_turn_on()
    coordinator.async_patch_device.assert_awaited_once_with(
        "dev1", {"nightModeBrightness": 50}
    )


def test_number_native_value_and_device_info(coordinator: TronbytCoordinator):
    """Validate number entity properties."""
    entity = number_mod.TronbytNumber(
        coordinator, "dev1", number_mod.NUMBER_DESCRIPTIONS[0]
    )
    assert entity.native_value == 90
    info = entity.device_info
    assert info["identifiers"] == {(DOMAIN, "dev1")}
    assert info["model"] == "Model X"
    assert info["sw_version"] == "1.2.3"
    assert info["hw_version"] == "ESP32"
    assert info["connections"] == {
        (CONNECTION_NETWORK_MAC, "cc:dd:ee:ff:00:11"),
    }


@pytest.mark.asyncio
async def test_number_clamps_patch_payload(coordinator: TronbytCoordinator):
    """Ensure values are clamped to coordinator constraints before PATCH."""
    entity = number_mod.TronbytNumber(
        coordinator, "dev1", number_mod.NUMBER_DESCRIPTIONS[0]
    )
    coordinator.async_patch_device = AsyncMock()
    await entity.async_set_native_value(-5)
    coordinator.async_patch_device.assert_awaited_once_with("dev1", {"intervalSec": 1})


def test_time_entity_native_value_and_device_info(coordinator: TronbytCoordinator):
    """Verify time parsing with HH:MM inputs."""
    entity = time_mod.TronbytTime(coordinator, "dev1", time_mod.TIME_DESCRIPTIONS[0])

    assert entity.native_value == time_obj(21, 0, 0)
    info = entity.device_info
    assert info["name"] == "Living Room"
    assert info["sw_version"] == "1.2.3"


@pytest.mark.asyncio
async def test_time_entity_set_value_formats_payload(coordinator: TronbytCoordinator):
    """Ensure time updates send HH:MM payloads and support clearing values."""
    entity = time_mod.TronbytTime(coordinator, "dev1", time_mod.TIME_DESCRIPTIONS[2])
    coordinator.async_patch_device = AsyncMock()

    await entity.async_set_value(time_obj(7, 45))
    coordinator.async_patch_device.assert_awaited_once_with(
        "dev1", {"dimModeStartTime": "07:45"}
    )

    coordinator.async_patch_device.reset_mock()
    await entity.async_set_value(None)
    coordinator.async_patch_device.assert_awaited_once_with(
        "dev1", {"dimModeStartTime": ""}
    )


def test_select_options_and_current_option(coordinator: TronbytCoordinator):
    """Select options should include human readable labels with IDs."""
    entity = select_mod.TronbytSelect(
        coordinator, "dev1", select_mod.SELECT_DESCRIPTIONS[0]
    )
    options = entity.options
    assert options[0] == select_mod.NONE_OPTION
    assert "Custom Clock-477" in options
    assert "999" in options
    assert entity.current_option == "Custom Clock-477"


@pytest.mark.asyncio
async def test_select_option_updates_device(coordinator: TronbytCoordinator):
    """Selecting a new option sends the de-suffixed installation id."""
    entity = select_mod.TronbytSelect(
        coordinator, "dev1", select_mod.SELECT_DESCRIPTIONS[1]
    )
    coordinator.async_patch_device = AsyncMock()

    await entity.async_select_option("Weather-217")
    coordinator.async_patch_device.assert_awaited_once_with(
        "dev1", {"pinnedApp": "217"}
    )

    coordinator.async_patch_device.reset_mock()
    await entity.async_select_option(select_mod.NONE_OPTION)
    coordinator.async_patch_device.assert_awaited_once_with("dev1", {"pinnedApp": ""})


def test_select_normalize_value():
    """Ensure select normalization collapses blank values to None."""
    normalize = select_mod.TronbytSelect._normalize_value
    assert normalize(None) is None
    assert normalize("  ") is None
    assert normalize("None") is None
    assert normalize(select_mod.NONE_OPTION) is None
    assert normalize("Custom") == "Custom"


def test_night_mode_switch_reports_state(coordinator: TronbytCoordinator):
    """Validate the night mode switch state and metadata."""
    entity = switch_mod.TronbytNightModeSwitch(coordinator, "dev1")
    info = entity.device_info
    assert info["identifiers"] == {(DOMAIN, "dev1")}
    assert entity.is_on is True


@pytest.mark.asyncio
async def test_night_mode_switch_updates_both_flags(coordinator: TronbytCoordinator):
    """Switch updates should send both night mode and legacy auto dim flags."""
    entity = switch_mod.TronbytNightModeSwitch(coordinator, "dev1")
    coordinator.async_patch_device = AsyncMock()

    await entity.async_turn_off()
    coordinator.async_patch_device.assert_awaited_once_with(
        "dev1",
        {"nightModeEnabled": False},
    )


def test_installation_switch_name_and_state(coordinator: TronbytCoordinator):
    """Ensure installation switches include the hyphenated label."""
    entity = switch_mod.TronbytInstallationSwitch(coordinator, "dev1", "477")
    assert entity.name == "Enable Custom Clock-477"
    assert entity.is_on is True


@pytest.mark.asyncio
async def test_installation_switch_toggles_installation(
    coordinator: TronbytCoordinator,
):
    """Switch toggles should call the installation PATCH helper."""
    entity = switch_mod.TronbytInstallationSwitch(coordinator, "dev1", "217")
    coordinator.async_patch_installation = AsyncMock()

    await entity.async_turn_on()
    coordinator.async_patch_installation.assert_awaited_once_with(
        "dev1", "217", {"enabled": True}
    )

    coordinator.async_patch_installation.reset_mock()
    await entity.async_turn_off()
    coordinator.async_patch_installation.assert_awaited_once_with(
        "dev1", "217", {"enabled": False}
    )


@pytest.mark.asyncio
async def test_reboot_button(coordinator: TronbytCoordinator):
    """Test reboot button calls correct async method."""
    entity = button_mod.TronbytButton(coordinator, "dev1")
    coordinator.async_reboot_device = AsyncMock()
    await entity.async_press()
    coordinator.async_reboot_device.assert_awaited_once_with("dev1")


def test_text_entity_values(coordinator: TronbytCoordinator):
    """Test text entity values extraction."""
    # SSID
    entity = text_mod.TronbytText(coordinator, "dev1", text_mod.TEXT_DESCRIPTIONS[0])
    assert entity.native_value == "MyWiFi"

    # ImageURL
    entity = text_mod.TronbytText(coordinator, "dev1", text_mod.TEXT_DESCRIPTIONS[1])
    assert entity.native_value == "http://img"


@pytest.mark.asyncio
async def test_text_entity_update(coordinator: TronbytCoordinator):
    """Test text entity update calls firmware settings."""
    entity = text_mod.TronbytText(
        coordinator,
        "dev1",
        text_mod.TEXT_DESCRIPTIONS[2],  # Hostname
    )
    coordinator.async_update_firmware_settings = AsyncMock()

    await entity.async_set_value("newhost")
    coordinator.async_update_firmware_settings.assert_awaited_once_with(
        "dev1", {"hostname": "newhost"}
    )


def test_firmware_switch_values(coordinator: TronbytCoordinator):
    """Test firmware switch values extraction."""
    # SkipDisplayVersion
    entity = switch_mod.TronbytFirmwareSwitch(
        coordinator, "dev1", switch_mod.SWITCH_DESCRIPTIONS[0]
    )
    assert entity.is_on is True

    # APMode
    entity = switch_mod.TronbytFirmwareSwitch(
        coordinator, "dev1", switch_mod.SWITCH_DESCRIPTIONS[1]
    )
    assert entity.is_on is False


@pytest.mark.asyncio
async def test_firmware_switch_update(coordinator: TronbytCoordinator):
    """Test firmware switch update calls firmware settings."""
    entity = switch_mod.TronbytFirmwareSwitch(
        coordinator,
        "dev1",
        switch_mod.SWITCH_DESCRIPTIONS[2],  # PreferIPv6
    )
    coordinator.async_update_firmware_settings = AsyncMock()

    await entity.async_turn_off()
    coordinator.async_update_firmware_settings.assert_awaited_once_with(
        "dev1", {"preferIPv6": False}
    )


def test_config_select_values(coordinator: TronbytCoordinator):
    """Test config select (WifiPowerSave)."""
    entity = select_mod.TronbytConfigSelect(
        coordinator, "dev1", select_mod.CONFIG_SELECT_DESCRIPTIONS[0]
    )
    # device payload has 1 -> min
    assert entity.current_option == "min"
    assert "min" in entity.options
    assert "off" in entity.options


@pytest.mark.asyncio
async def test_config_select_update(coordinator: TronbytCoordinator):
    """Test config select update calls firmware settings."""
    entity = select_mod.TronbytConfigSelect(
        coordinator, "dev1", select_mod.CONFIG_SELECT_DESCRIPTIONS[0]
    )
    coordinator.async_update_firmware_settings = AsyncMock()

    await entity.async_select_option("max")
    coordinator.async_update_firmware_settings.assert_awaited_once_with(
        "dev1", {"wifiPowerSave": 2}
    )


def test_firmware_update_entity_properties(coordinator: TronbytCoordinator):
    """Firmware update entity should expose versions, features, and status."""
    entity = update_mod.TronbytFirmwareUpdateEntity(coordinator, "dev1")

    assert entity.unique_id == "tronbyt-firmware-dev1"
    assert entity.device_class == UpdateDeviceClass.FIRMWARE
    assert entity.installed_version == "v1.7.4"
    assert entity.latest_version == "v1.7.5"
    assert entity.in_progress is False
    assert (
        entity.release_url
        == "https://github.com/tronbyt/firmware-esp32/releases/tag/v1.7.5"
    )
    assert entity.supported_features == (
        UpdateEntityFeature.INSTALL
        | UpdateEntityFeature.SPECIFIC_VERSION
        | UpdateEntityFeature.RELEASE_NOTES
    )
    assert entity.version_is_newer("v1.7.5", "v1.7.4") is True

    # Non-OTA device (e.g. Pixoticker) should not advertise INSTALL/SPECIFIC_VERSION
    coordinator.data[0]["firmware"]["ota_supported"] = False
    coordinator.data[0]["firmware"]["pending_update"] = True
    assert entity.supported_features == UpdateEntityFeature.RELEASE_NOTES
    assert entity.in_progress is True


def test_firmware_update_version_is_newer_respects_server_flag(
    coordinator: TronbytCoordinator,
):
    """Running a newer version than cached must not falsely show update available."""
    coordinator.data[0]["firmware"]["installed_version"] = "v1.8.0"
    coordinator.data[0]["firmware"]["latest_version"] = "v1.7.5"
    coordinator.data[0]["firmware"]["update_available"] = False

    entity = update_mod.TronbytFirmwareUpdateEntity(coordinator, "dev1")
    assert entity.version_is_newer("v1.7.5", "v1.8.0") is False


@pytest.mark.asyncio
async def test_firmware_update_entity_install_and_release_notes(
    coordinator: TronbytCoordinator,
):
    """Update entity delegates install (with force on non-upgrade) and release notes."""
    entity = update_mod.TronbytFirmwareUpdateEntity(coordinator, "dev1")
    coordinator.async_trigger_ota = AsyncMock()
    coordinator.async_get_firmware_release_notes = AsyncMock(
        return_value={"version": "v1.7.5", "body": "## Changes\n- Fix OTA"}
    )

    notes = await entity.async_release_notes()
    assert notes == "## Changes\n- Fix OTA"
    coordinator.async_get_firmware_release_notes.assert_awaited_once_with(
        "dev1", "v1.7.5"
    )

    # Default install button (version=None) -> upgrade-only (force=False)
    await entity.async_install(None, False)
    coordinator.async_trigger_ota.assert_awaited_once_with(
        "dev1", version=None, force=False
    )

    # Explicit latest upgrade -> force=False
    coordinator.async_trigger_ota.reset_mock()
    await entity.async_install("v1.7.5", False)
    coordinator.async_trigger_ota.assert_awaited_once_with(
        "dev1", version="v1.7.5", force=False
    )

    # Explicit downgrade / reinstall -> force=True
    coordinator.async_trigger_ota.reset_mock()
    await entity.async_install("v1.7.3", False)
    coordinator.async_trigger_ota.assert_awaited_once_with(
        "dev1", version="v1.7.3", force=True
    )

    coordinator.async_trigger_ota.reset_mock()
    await entity.async_install("v1.7.4", False)
    coordinator.async_trigger_ota.assert_awaited_once_with(
        "dev1", version="v1.7.4", force=True
    )


@pytest.mark.asyncio
async def test_update_platform_setup_skips_non_firmware_devices(
    hass, coordinator: TronbytCoordinator
):
    """Firmware devices get stable (enabled) and beta (disabled by default) entities."""
    coordinator.data.append({"id": "dev2", "name": "Other", "firmware": None})
    hass.data.setdefault(DOMAIN, {})[DATA_COORDINATOR] = coordinator

    added: list[Any] = []
    await update_mod.async_setup_entry(hass, None, added.extend)

    assert len(added) == 2
    stable, beta = added
    assert stable.unique_id == "tronbyt-firmware-dev1"
    assert stable.entity_registry_enabled_default is True
    assert beta.unique_id == "tronbyt-firmware-beta-dev1"
    assert beta.entity_registry_enabled_default is False


@pytest.mark.asyncio
async def test_beta_firmware_update_entity_properties_and_install(
    coordinator: TronbytCoordinator,
):
    """Beta update entity tracks prereleases and falls back to installed when none exist."""
    entity = update_mod.TronbytFirmwareUpdateEntity(coordinator, "dev1", beta=True)
    coordinator.async_trigger_ota = AsyncMock()
    coordinator.async_get_firmware_release_notes = AsyncMock(
        return_value={"version": "v1.8.0-beta.1", "body": "Beta changes"}
    )

    assert entity.unique_id == "tronbyt-firmware-beta-dev1"
    assert entity.translation_key == "beta_firmware"
    assert entity.entity_registry_enabled_default is False
    assert entity.installed_version == "v1.7.4"
    assert entity.latest_version == "v1.8.0-beta.1"
    assert (
        entity.release_url
        == "https://github.com/tronbyt/firmware-esp32/releases/tag/v1.8.0-beta.1"
    )
    assert entity.version_is_newer("v1.8.0-beta.1", "v1.7.4") is True

    notes = await entity.async_release_notes()
    assert notes == "Beta changes"
    coordinator.async_get_firmware_release_notes.assert_awaited_once_with(
        "dev1", "v1.8.0-beta.1"
    )

    # Clicking Install on the Beta entity must explicitly request the beta version
    # (not version=None, which defaults to stable on the server).
    await entity.async_install(None, False)
    coordinator.async_trigger_ota.assert_awaited_once_with(
        "dev1", version="v1.8.0-beta.1", force=False
    )

    # When no beta newer than stable exists, latest_version falls back to installed_version
    # so HA shows "Up to date" rather than "Unknown", and release notes return None.
    coordinator.data[0]["firmware"]["latest_beta_version"] = None
    coordinator.data[0]["firmware"]["beta_update_available"] = False
    coordinator.data[0]["firmware"]["beta_release_url"] = None
    coordinator.async_get_firmware_release_notes.reset_mock()

    assert entity.latest_version == "v1.7.4"
    assert entity.release_url is None
    assert entity.version_is_newer("v1.7.4", "v1.7.4") is False
    assert await entity.async_release_notes() is None
    coordinator.async_get_firmware_release_notes.assert_not_awaited()

    coordinator.async_trigger_ota.reset_mock()
    with pytest.raises(HomeAssistantError, match="No beta firmware"):
        await entity.async_install(None, False)
    coordinator.async_trigger_ota.assert_not_awaited()
