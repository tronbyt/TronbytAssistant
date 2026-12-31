"""Tests for all TronbytAssistant entity platforms."""

from __future__ import annotations

from copy import deepcopy
from datetime import time as time_obj
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from homeassistant.components.button import ButtonDeviceClass
from homeassistant.components.update import UpdateDeviceClass, UpdateEntityFeature
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tronbytassistant import (
    button as button_mod,
    light as light_mod,
    number as number_mod,
    select as select_mod,
    switch as switch_mod,
    text as text_mod,
    time as time_mod,
    update as update_mod,
)
from custom_components.tronbytassistant.const import DOMAIN
from custom_components.tronbytassistant.coordinator import TronbytCoordinator


@pytest.fixture
def device_payload() -> dict[str, Any]:
    """Return a canonical normalized device payload used across entity tests."""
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
            "end": "06:15:30",
            "brightness": 25,
        },
        "dim_mode": {"start": "10:00", "brightness": 30},
        "pinned_app": "my-uuid-217",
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
            {"id": "my-uuid-217", "appID": "Weather", "enabled": False},
            {"id": "999", "appID": None, "enabled": True},
        ],
    }


@pytest.fixture
def coordinator(
    hass: HomeAssistant, device_payload: dict[str, Any]
) -> TronbytCoordinator:
    """Coordinator instance with seeded device data."""
    coord = TronbytCoordinator(hass, MagicMock())
    coord.data = {"dev1": deepcopy(device_payload)}
    coord.last_update_success = True
    return coord


def test_entity_available_respects_coordinator_status(
    coordinator: TronbytCoordinator,
) -> None:
    """Entities become unavailable when coordinator polling fails or device vanishes."""
    entity = button_mod.TronbytButton(coordinator, "dev1")
    assert entity.available is True

    coordinator.last_update_success = False
    assert entity.available is False

    coordinator.last_update_success = True
    coordinator.data = {}
    assert entity.available is False


def test_value_from_device() -> None:
    """Ensure the helper safely drills into nested structures."""
    device = {"a": {"b": {"c": 5}}, "bad": "not-an-int"}
    assert light_mod._value_from_device(device, ("a", "b", "c")) == 5
    assert light_mod._value_from_device(device, ("a", "missing")) is None
    assert light_mod._value_from_device(device, ("a", "b", "c", "d")) is None
    assert light_mod._value_from_device(device, ("bad",)) is None


@pytest.mark.asyncio
async def test_light_brightness_controls_and_min_clamp(
    coordinator: TronbytCoordinator,
) -> None:
    """Verify brightness math, minimum brightness non-zero clamp, and turn off."""
    entity = light_mod.TronbytLight(
        coordinator, "dev1", light_mod.LIGHT_DESCRIPTIONS[0]
    )
    coordinator.async_patch_device = AsyncMock()

    assert entity.unique_id == "tronbyt-brightness-dev1"
    assert entity.brightness == 204
    assert entity.is_on is True
    assert entity.extra_state_attributes == {}

    await entity.async_turn_on(brightness=64)
    coordinator.async_patch_device.assert_awaited_once_with("dev1", {"brightness": 25})

    # Minimum non-zero brightness (1/255) must clamp to 1%, not 0% (off)
    coordinator.async_patch_device.reset_mock()
    await entity.async_turn_on(brightness=1)
    coordinator.async_patch_device.assert_awaited_once_with("dev1", {"brightness": 1})

    # Explicit 0 turns off
    coordinator.async_patch_device.reset_mock()
    await entity.async_turn_on(brightness=0)
    coordinator.async_patch_device.assert_awaited_once_with("dev1", {"brightness": 0})

    coordinator.async_patch_device.reset_mock()
    await entity.async_turn_off()
    coordinator.async_patch_device.assert_awaited_once_with("dev1", {"brightness": 0})


@pytest.mark.asyncio
async def test_light_restore_state_and_history(
    coordinator: TronbytCoordinator,
) -> None:
    """Light restores last_brightness across restarts and falls back to default."""
    coordinator.data["dev1"]["brightness"] = 0
    entity = light_mod.TronbytLight(
        coordinator, "dev1", light_mod.LIGHT_DESCRIPTIONS[0]
    )
    coordinator.async_patch_device = AsyncMock()
    entity.async_write_ha_state = lambda: None

    # Restore from last_brightness attribute
    entity.async_get_last_state = AsyncMock(
        return_value=State("light.test", "off", {"last_brightness": 153})
    )
    await entity.async_added_to_hass()
    assert entity._last_brightness == 153
    assert entity.extra_state_attributes == {"last_brightness": 153}

    await entity.async_turn_on()
    coordinator.async_patch_device.assert_awaited_once_with("dev1", {"brightness": 60})

    # Fallback to ATTR_BRIGHTNESS and invalid value handling
    entity2 = light_mod.TronbytLight(
        coordinator, "dev1", light_mod.LIGHT_DESCRIPTIONS[0]
    )
    entity2.async_get_last_state = AsyncMock(
        return_value=State("light.test", "on", {"brightness": "invalid"})
    )
    await entity2.async_added_to_hass()
    assert entity2._last_brightness is None

    # Coordinator update records non-zero brightness and keeps it after turning off
    coordinator.data["dev1"]["brightness"] = 80
    entity2.async_write_ha_state = lambda: None
    entity2._handle_coordinator_update()
    assert entity2._last_brightness == 204
    coordinator.data["dev1"]["brightness"] = 0
    entity2._handle_coordinator_update()
    assert entity2.is_on is False
    assert entity2._last_brightness == 204


@pytest.mark.asyncio
async def test_night_mode_brightness_defaults_and_missing_device(
    coordinator: TronbytCoordinator,
) -> None:
    """Night mode light uses default_on when brightness is None."""
    coordinator.data["dev1"]["night_mode"]["brightness"] = None
    entity = light_mod.TronbytLight(
        coordinator, "dev1", light_mod.LIGHT_DESCRIPTIONS[1]
    )
    coordinator.async_patch_device = AsyncMock()

    assert entity.brightness is None
    assert entity.is_on is None
    await entity.async_turn_on()
    coordinator.async_patch_device.assert_awaited_once_with(
        "dev1", {"nightModeBrightness": 50}
    )

    coordinator.data = {}
    assert entity.brightness is None


@pytest.mark.asyncio
async def test_number_entity(coordinator: TronbytCoordinator) -> None:
    """Validate number entity properties, clamping, and missing device handling."""
    entity = number_mod.TronbytNumber(
        coordinator, "dev1", number_mod.NUMBER_DESCRIPTIONS[0]
    )
    assert entity.native_value == 90
    info = entity.device_info
    assert info["identifiers"] == {(DOMAIN, "dev1")}
    assert info["model"] == "Model X"
    assert info["sw_version"] == "1.2.3"
    assert info["hw_version"] == "ESP32"
    assert info["connections"] == {(CONNECTION_NETWORK_MAC, "cc:dd:ee:ff:00:11")}

    coordinator.async_patch_device = AsyncMock()
    await entity.async_set_native_value(-5)
    coordinator.async_patch_device.assert_awaited_once_with("dev1", {"intervalSec": 1})

    coordinator.data["dev1"]["interval"] = None
    assert entity.native_value is None
    coordinator.data = {}
    assert entity.native_value is None


@pytest.mark.asyncio
async def test_time_entity(coordinator: TronbytCoordinator) -> None:
    """Verify HH:MM, HH:MM:SS, malformed values, and set/clear payloads."""
    start_entity = time_mod.TronbytTime(
        coordinator, "dev1", time_mod.TIME_DESCRIPTIONS[0]
    )
    end_entity = time_mod.TronbytTime(
        coordinator, "dev1", time_mod.TIME_DESCRIPTIONS[1]
    )
    dim_entity = time_mod.TronbytTime(
        coordinator, "dev1", time_mod.TIME_DESCRIPTIONS[2]
    )

    assert start_entity.native_value == time_obj(21, 0, 0)
    assert end_entity.native_value == time_obj(6, 15, 30)

    coordinator.data["dev1"]["night_mode"]["start"] = "bad:time:here:extra"
    assert start_entity.native_value is None
    coordinator.data["dev1"]["night_mode"]["start"] = "99:99"
    assert start_entity.native_value is None
    coordinator.data["dev1"]["night_mode"]["start"] = ""
    assert start_entity.native_value is None

    coordinator.async_patch_device = AsyncMock()
    await dim_entity.async_set_value(time_obj(7, 45))
    coordinator.async_patch_device.assert_awaited_once_with(
        "dev1", {"dimModeStartTime": "07:45"}
    )
    coordinator.async_patch_device.reset_mock()
    await dim_entity.async_set_value(None)
    coordinator.async_patch_device.assert_awaited_once_with(
        "dev1", {"dimModeStartTime": ""}
    )

    coordinator.data = {}
    assert dim_entity.native_value is None


@pytest.mark.asyncio
async def test_select_entities_including_hyphenated_ids(
    coordinator: TronbytCoordinator,
) -> None:
    """Select handles hyphenated installation IDs, none option, and invalid config."""
    night_select = select_mod.TronbytSelect(
        coordinator, "dev1", select_mod.SELECT_DESCRIPTIONS[0]
    )
    pinned_select = select_mod.TronbytSelect(
        coordinator, "dev1", select_mod.SELECT_DESCRIPTIONS[1]
    )
    coordinator.async_patch_device = AsyncMock()

    options = night_select.options
    assert options[0] == select_mod.NONE_OPTION
    assert "Custom Clock-477" in options
    assert "Weather-my-uuid-217" in options
    assert "999" in options
    assert night_select.current_option == "Custom Clock-477"
    assert pinned_select.current_option == "Weather-my-uuid-217"

    # Selecting an option whose installation ID contains hyphens must preserve full ID
    await pinned_select.async_select_option("Weather-my-uuid-217")
    coordinator.async_patch_device.assert_awaited_once_with(
        "dev1", {"pinnedApp": "my-uuid-217"}
    )

    coordinator.async_patch_device.reset_mock()
    await pinned_select.async_select_option(select_mod.NONE_OPTION)
    coordinator.async_patch_device.assert_awaited_once_with("dev1", {"pinnedApp": ""})

    coordinator.data["dev1"]["pinned_app"] = "unmatched"
    assert pinned_select.current_option == "unmatched"
    coordinator.data["dev1"]["pinned_app"] = None
    assert pinned_select.current_option == select_mod.NONE_OPTION

    # Config select (wifi_power_save)
    wifi_select = select_mod.TronbytConfigSelect(
        coordinator, "dev1", select_mod.CONFIG_SELECT_DESCRIPTIONS[0]
    )
    coordinator.async_update_firmware_settings = AsyncMock()
    assert wifi_select.current_option == "min"
    await wifi_select.async_select_option("max")
    coordinator.async_update_firmware_settings.assert_awaited_once_with(
        "dev1", {"wifiPowerSave": 2}
    )

    with pytest.raises(ServiceValidationError):
        await wifi_select.async_select_option("invalid")

    coordinator.data["dev1"]["info"]["wifi_power_save"] = 99
    assert wifi_select.current_option is None

    coordinator.data = {}
    assert night_select.options == [select_mod.NONE_OPTION]
    assert night_select.current_option is None
    assert wifi_select.current_option is None


@pytest.mark.asyncio
async def test_switch_entities(coordinator: TronbytCoordinator) -> None:
    """Validate night mode, installation, and firmware configuration switches."""
    night = switch_mod.TronbytNightModeSwitch(coordinator, "dev1")
    coordinator.async_patch_device = AsyncMock()
    assert night.is_on is True
    await night.async_turn_off()
    coordinator.async_patch_device.assert_awaited_once_with(
        "dev1", {"nightModeEnabled": False}
    )
    coordinator.async_patch_device.reset_mock()
    await night.async_turn_on()
    coordinator.async_patch_device.assert_awaited_once_with(
        "dev1", {"nightModeEnabled": True}
    )

    # Fallback to auto_dim when night_mode.enabled is None
    coordinator.data["dev1"]["night_mode"]["enabled"] = None
    coordinator.data["dev1"]["auto_dim"] = True
    assert night.is_on is True

    # Installation switch
    inst = switch_mod.TronbytInstallationSwitch(coordinator, "dev1", "477")
    coordinator.async_patch_installation = AsyncMock()
    assert inst.available is True
    assert inst.name == "Enable Custom Clock-477"
    assert inst.is_on is True
    await inst.async_turn_off()
    coordinator.async_patch_installation.assert_awaited_once_with(
        "dev1", "477", {"enabled": False}
    )
    coordinator.async_patch_installation.reset_mock()
    await inst.async_turn_on()
    coordinator.async_patch_installation.assert_awaited_once_with(
        "dev1", "477", {"enabled": True}
    )

    # Coordinator update refreshes translation placeholder
    inst.async_write_ha_state = lambda: None
    coordinator.data["dev1"]["installations"][0]["appID"] = "NewClock"
    inst._handle_coordinator_update()
    assert inst._attr_translation_placeholders == {"label": "NewClock-477"}

    # Missing installation makes switch unavailable
    coordinator.data["dev1"]["installations"] = []
    assert inst.available is False
    assert inst.is_on is None

    # Firmware switch
    fw_sw = switch_mod.TronbytFirmwareSwitch(
        coordinator, "dev1", switch_mod.SWITCH_DESCRIPTIONS[2]
    )
    coordinator.async_update_firmware_settings = AsyncMock()
    assert fw_sw.is_on is True
    await fw_sw.async_turn_off()
    coordinator.async_update_firmware_settings.assert_awaited_once_with(
        "dev1", {"preferIPv6": False}
    )
    coordinator.async_update_firmware_settings.reset_mock()
    await fw_sw.async_turn_on()
    coordinator.async_update_firmware_settings.assert_awaited_once_with(
        "dev1", {"preferIPv6": True}
    )

    coordinator.data = {}
    assert night.is_on is None
    assert fw_sw.is_on is None


@pytest.mark.asyncio
async def test_button_and_text_entities(coordinator: TronbytCoordinator) -> None:
    """Test restart button and firmware text entities."""
    btn = button_mod.TronbytButton(coordinator, "dev1")
    assert btn.device_class == ButtonDeviceClass.RESTART
    coordinator.async_reboot_device = AsyncMock()
    await btn.async_press()
    coordinator.async_reboot_device.assert_awaited_once_with("dev1")

    txt = text_mod.TronbytText(coordinator, "dev1", text_mod.TEXT_DESCRIPTIONS[2])
    assert txt.native_value == "myhost"
    coordinator.async_update_firmware_settings = AsyncMock()
    await txt.async_set_value("newhost")
    coordinator.async_update_firmware_settings.assert_awaited_once_with(
        "dev1", {"hostname": "newhost"}
    )

    coordinator.data = {}
    assert txt.native_value is None


@pytest.mark.asyncio
async def test_firmware_update_entities_stable_and_beta(
    coordinator: TronbytCoordinator,
) -> None:
    """Validate stable and beta Update entities, OTA triggers, and release notes."""
    stable = update_mod.TronbytFirmwareUpdateEntity(coordinator, "dev1")
    beta = update_mod.TronbytFirmwareUpdateEntity(coordinator, "dev1", beta=True)
    coordinator.async_trigger_ota = AsyncMock()
    coordinator.async_get_firmware_release_notes = AsyncMock(
        return_value={"version": "v1.7.5", "body": "## Changes\n- Fix OTA"}
    )

    assert stable.unique_id == "tronbyt-firmware-dev1"
    assert stable.device_class == UpdateDeviceClass.FIRMWARE
    assert stable.installed_version == "v1.7.4"
    assert stable.latest_version == "v1.7.5"
    assert stable.in_progress is False
    assert (
        stable.release_url
        == "https://github.com/tronbyt/firmware-esp32/releases/tag/v1.7.5"
    )
    assert stable.supported_features == (
        UpdateEntityFeature.INSTALL
        | UpdateEntityFeature.SPECIFIC_VERSION
        | UpdateEntityFeature.RELEASE_NOTES
    )
    assert stable.version_is_newer("v1.7.5", "v1.7.4") is True
    assert await stable.async_release_notes() == "## Changes\n- Fix OTA"

    await stable.async_install(None, False)
    coordinator.async_trigger_ota.assert_awaited_with("dev1", version=None, force=False)
    await stable.async_install("v1.7.5", False)
    coordinator.async_trigger_ota.assert_awaited_with(
        "dev1", version="v1.7.5", force=False
    )
    await stable.async_install("v1.7.3", False)
    coordinator.async_trigger_ota.assert_awaited_with(
        "dev1", version="v1.7.3", force=True
    )

    # Beta install sends explicit beta version
    assert beta.unique_id == "tronbyt-firmware-beta-dev1"
    assert beta.entity_registry_enabled_default is False
    assert beta.latest_version == "v1.8.0-beta.1"
    assert beta.version_is_newer("v1.8.0-beta.1", "v1.7.4") is True
    await beta.async_install(None, False)
    coordinator.async_trigger_ota.assert_awaited_with(
        "dev1", version="v1.8.0-beta.1", force=False
    )

    # No beta available falls back to installed_version and raises on install
    coordinator.data["dev1"]["firmware"]["latest_beta_version"] = None
    coordinator.data["dev1"]["firmware"]["beta_update_available"] = False
    coordinator.data["dev1"]["firmware"]["beta_release_url"] = None
    coordinator.data["dev1"]["firmware"]["ota_supported"] = False
    coordinator.data["dev1"]["firmware"]["pending_update"] = True

    assert stable.supported_features == UpdateEntityFeature.RELEASE_NOTES
    assert stable.in_progress is True
    assert beta.latest_version == "v1.7.4"
    assert beta.release_url is None
    assert beta.version_is_newer("v1.7.4", "v1.7.4") is False
    assert await beta.async_release_notes() is None

    with pytest.raises(HomeAssistantError) as exc_info:
        await beta.async_install(None, False)
    assert exc_info.value.translation_key == "no_beta_firmware_available"

    # Non-dict release notes / missing firmware
    coordinator.async_get_firmware_release_notes.return_value = None
    assert await stable.async_release_notes() is None

    coordinator.data["dev1"]["firmware"] = None
    assert stable.available is False
    assert stable.installed_version == "1.2.3"
    assert stable.latest_version is None
    assert stable.release_url is None
    assert await stable.async_release_notes() is None

    coordinator.data = {}
    assert stable.installed_version is None


@pytest.mark.asyncio
async def test_dynamic_device_and_firmware_discovery(
    hass: HomeAssistant, device_payload: dict[str, Any]
) -> None:
    """Platforms dynamically add entities when new devices, installs, or firmware appear."""
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)

    coord = TronbytCoordinator(hass, MagicMock(), entry)
    dev_no_fw = deepcopy(device_payload)
    dev_no_fw["firmware"] = None
    coord.data = {"dev1": dev_no_fw}
    entry.runtime_data = coord

    added_updates: list[Any] = []
    added_switches: list[Any] = []
    added_buttons: list[Any] = []
    await update_mod.async_setup_entry(hass, entry, added_updates.extend)
    await switch_mod.async_setup_entry(hass, entry, added_switches.extend)
    await button_mod.async_setup_entry(hass, entry, added_buttons.extend)

    assert len(added_updates) == 0
    assert len(added_buttons) == 1
    initial_switch_count = len(added_switches)

    # Simulate server upgrade adding firmware + a brand-new device + new installation
    new_data = deepcopy(coord.data)
    new_data["dev1"]["firmware"] = deepcopy(device_payload["firmware"])
    new_data["dev1"]["installations"].append(
        {"id": "new_inst", "appID": "News", "enabled": True}
    )
    dev2 = deepcopy(device_payload)
    dev2["id"] = "dev2"
    dev2["name"] = "Bedroom"
    dev2["installations"] = []
    new_data["dev2"] = dev2

    coord.async_set_updated_data(new_data)

    # 2 update entities for dev1 + 2 for dev2
    assert len(added_updates) == 4
    # 1 new button for dev2
    assert len(added_buttons) == 2
    # 1 new installation switch for dev1 + 5 device switches for dev2
    assert len(added_switches) == initial_switch_count + 6
