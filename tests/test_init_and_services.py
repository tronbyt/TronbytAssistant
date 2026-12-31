"""Integration lifecycle, diagnostics, and service action tests."""

from __future__ import annotations

from copy import deepcopy
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tronbytassistant import async_setup
from custom_components.tronbytassistant.api import TronbytApiError
from custom_components.tronbytassistant.const import (
    ATTR_ARGS,
    ATTR_BACKGROUND_COLOR,
    ATTR_COALESCE_ID,
    ATTR_COLOR,
    ATTR_CONT_TYPE,
    ATTR_CONTENT,
    ATTR_CONTENT_ID,
    ATTR_CUSTOM_CONT,
    ATTR_DEVICE_IDS,
    ATTR_DEVICE_NAME,
    ATTR_EMOJI,
    ATTR_FONT,
    ATTR_PUBLISH_TYPE,
    ATTR_TEXT_TYPE,
    ATTR_TITLE_COLOR,
    ATTR_TITLE_CONTENT,
    ATTR_TITLE_FONT,
    CONF_API_URL,
    CONF_TOKEN,
    CONF_VERIFY_SSL,
    DOMAIN,
)
from custom_components.tronbytassistant.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.tronbytassistant.services import (
    SERVICE_DELETE,
    SERVICE_PUSH,
    SERVICE_TEXT,
    normalize_color,
    validate_coalesce_id,
    validate_content_id,
)

RAW_DEVICE: dict[str, Any] = {
    "id": "dev1",
    "displayName": "Living Room",
    "type": "Tidbyt Gen 2",
    "intervalSec": 30,
    "brightness": 50,
    "nightMode": {
        "enabled": False,
        "app": "",
        "startTime": "22:00",
        "endTime": "07:00",
        "brightness": 10,
    },
    "dimMode": {"startTime": "20:00", "brightness": 20},
    "pinnedApp": "",
    "info": {
        "firmwareVersion": "v1.7.4",
        "firmwareType": "ESP32-S3",
        "macAddress": "aa:bb:cc:dd:ee:ff",
        "ssid": "SecretSSID",
        "syslogAddr": "10.0.0.5:514",
        "imageUrl": "http://internal/img",
        "wifiPowerSave": 1,
    },
    "firmware": {
        "otaSupported": True,
        "installedVersion": "v1.7.4",
        "latestVersion": "v1.7.5",
        "updateAvailable": True,
        "pendingUpdate": False,
        "releaseUrl": "https://github.com/tronbyt/firmware-esp32/releases/tag/v1.7.5",
    },
}


async def _setup_loaded_entry(
    hass: HomeAssistant,
) -> tuple[MockConfigEntry, MagicMock]:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        title="tronbyt.local",
        data={
            CONF_API_URL: "https://tronbyt.local",
            CONF_TOKEN: "super-secret-key",
            CONF_VERIFY_SSL: True,
        },
    )
    entry.add_to_hass(hass)

    mock_client = MagicMock()
    mock_client.async_get_devices = AsyncMock(return_value=[deepcopy(RAW_DEVICE)])
    mock_client.async_get_installations = AsyncMock(
        return_value=[{"id": "inst1", "appID": "Clock", "enabled": True}]
    )
    mock_client.async_push_app = AsyncMock()
    mock_client.async_delete_installation = AsyncMock()

    with patch(
        "custom_components.tronbytassistant.TronbytApiClient",
        return_value=mock_client,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    return entry, mock_client


@pytest.mark.asyncio
async def test_setup_unload_and_diagnostics(hass: HomeAssistant) -> None:
    """Entry loads all platforms into runtime_data, serves redacted diagnostics, and unloads."""
    entry, _ = await _setup_loaded_entry(hass)

    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data is not None
    assert "dev1" in entry.runtime_data.data
    assert hass.services.has_service(DOMAIN, SERVICE_PUSH)
    assert hass.services.has_service(DOMAIN, SERVICE_TEXT)
    assert hass.services.has_service(DOMAIN, SERVICE_DELETE)

    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["entry"]["data"][CONF_TOKEN] == "**REDACTED**"
    info = diag["devices"]["dev1"]["info"]
    assert info["mac_address"] == "**REDACTED**"
    assert info["ssid"] == "**REDACTED**"
    assert info["syslog_addr"] == "**REDACTED**"
    assert info["image_url"] == "**REDACTED**"
    assert diag["devices"]["dev1"]["name"] == "Living Room"

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    # Bronze action-setup: services stay registered after unloading an entry
    assert hass.services.has_service(DOMAIN, SERVICE_PUSH)


@pytest.mark.asyncio
async def test_setup_entry_invalid_url_fails_setup(hass: HomeAssistant) -> None:
    """Invalid base URL in entry data raises ConfigEntryError -> SETUP_ERROR."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_API_URL: "ftp://bad", CONF_TOKEN: "tok", CONF_VERIFY_SSL: True},
    )
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR


@pytest.mark.asyncio
async def test_async_setup_yaml_import(hass: HomeAssistant) -> None:
    """YAML config initiates import flow only when no entry exists."""
    with patch.object(
        hass.config_entries.flow, "async_init", return_value=None
    ) as init_flow:
        assert await async_setup(
            hass,
            {DOMAIN: {CONF_API_URL: "https://example.com", CONF_TOKEN: "tok"}},
        )
        await hass.async_block_till_done()
    init_flow.assert_called_once()

    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    with patch.object(
        hass.config_entries.flow, "async_init", return_value=None
    ) as init_flow2:
        assert await async_setup(
            hass,
            {DOMAIN: {CONF_API_URL: "https://example.com", CONF_TOKEN: "tok"}},
        )
        await hass.async_block_till_done()
    init_flow2.assert_not_called()


@pytest.mark.asyncio
async def test_services_push_text_delete(hass: HomeAssistant) -> None:
    """Exercise push, text, and delete services including validation and error paths."""
    entry, mock_client = await _setup_loaded_entry(hass)
    dev_reg = dr.async_get(hass)
    ha_device = dev_reg.async_get_device(identifiers={(DOMAIN, "dev1")})
    assert ha_device is not None

    entry.runtime_data.async_request_refresh = AsyncMock()

    # 1. Built-in foreground push without contentid -> no refresh
    await hass.services.async_call(
        DOMAIN,
        SERVICE_PUSH,
        {
            ATTR_DEVICE_IDS: [ha_device.id],
            ATTR_CONTENT: "coffee",
            ATTR_COALESCE_ID: "morning_coffee-1",
            ATTR_PUBLISH_TYPE: "foreground",
        },
        blocking=True,
    )
    mock_client.async_push_app.assert_awaited_once_with(
        "dev1",
        {
            "config": {},
            "app_id": "coffee",
            "installationID": None,
            "coalesceID": "morning_coffee-1",
            "publish": "foreground",
        },
    )
    entry.runtime_data.async_request_refresh.assert_not_awaited()

    # 2. Custom push with contentid + semicolon arguments -> refreshes coordinator
    mock_client.async_push_app.reset_mock()
    await hass.services.async_call(
        DOMAIN,
        SERVICE_PUSH,
        {
            ATTR_DEVICE_NAME: "Living Room",
            ATTR_CUSTOM_CONT: "movie_night",
            ATTR_ARGS: "who=me;empty_ok=1;",
            ATTR_CONTENT_ID: "movie1",
        },
        blocking=True,
    )
    mock_client.async_push_app.assert_awaited_once_with(
        "dev1",
        {
            "config": {"who": "me", "empty_ok": "1"},
            "app_id": "movie_night",
            "installationID": "movie1",
            "publish": "foreground",
        },
    )
    entry.runtime_data.async_request_refresh.assert_awaited_once()

    # 3. Text service with title, colors (hex, named, RGB), font, emoji
    mock_client.async_push_app.reset_mock()
    await hass.services.async_call(
        DOMAIN,
        SERVICE_TEXT,
        {
            ATTR_DEVICE_IDS: ha_device.id,
            ATTR_CONTENT: "Hello",
            ATTR_TITLE_CONTENT: "Alert",
            ATTR_FONT: "tb-8",
            ATTR_TITLE_FONT: "5x8",
            ATTR_COLOR: "#FFF",
            ATTR_TITLE_COLOR: "red",
            ATTR_BACKGROUND_COLOR: [0, 128, 255],
            ATTR_EMOJI: "🚀",
        },
        blocking=True,
    )
    sent_payload = mock_client.async_push_app.await_args.args[1]
    assert sent_payload["app_id"] == "text-title"
    assert sent_payload["config"]["color"] == "#FFF"
    assert sent_payload["config"]["titlecolor"] == "ff0000"
    assert sent_payload["config"]["background_color"] == "0080ff"

    # Explicit texttype without title
    mock_client.async_push_app.reset_mock()
    await hass.services.async_call(
        DOMAIN,
        SERVICE_TEXT,
        {
            ATTR_DEVICE_IDS: [ha_device.id],
            ATTR_CONTENT: "Scroll",
            ATTR_TEXT_TYPE: "scrolling",
        },
        blocking=True,
    )
    assert mock_client.async_push_app.await_args.args[1]["app_id"] == "text-scrolling"

    # 4. Delete service
    entry.runtime_data.async_request_refresh.reset_mock()
    await hass.services.async_call(
        DOMAIN,
        SERVICE_DELETE,
        {ATTR_DEVICE_IDS: [ha_device.id], ATTR_CONTENT_ID: "movie1"},
        blocking=True,
    )
    mock_client.async_delete_installation.assert_awaited_once_with("dev1", "movie1")
    entry.runtime_data.async_request_refresh.assert_awaited_once()

    # 5. Validation errors raise ServiceValidationError
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_DELETE,
            {ATTR_DEVICE_IDS: [ha_device.id]},
            blocking=True,
        )

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_PUSH,
            {
                ATTR_DEVICE_IDS: [ha_device.id],
                ATTR_CONTENT: "coffee",
                ATTR_CONTENT_ID: "bad-id!",
            },
            blocking=True,
        )

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_PUSH,
            {
                ATTR_DEVICE_IDS: [ha_device.id],
                ATTR_CONTENT: "coffee",
                ATTR_COALESCE_ID: "bad space",
            },
            blocking=True,
        )

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_PUSH,
            {
                ATTR_DEVICE_IDS: [ha_device.id],
                ATTR_CONT_TYPE: "custom",
                ATTR_CUSTOM_CONT: "app",
                ATTR_ARGS: ["missing_equals"],
            },
            blocking=True,
        )

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_PUSH,
            {ATTR_DEVICE_IDS: [ha_device.id], ATTR_CONT_TYPE: "invalid"},
            blocking=True,
        )

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_PUSH,
            {ATTR_DEVICE_IDS: [ha_device.id]},
            blocking=True,
        )

    # Target resolution error branches
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, SERVICE_PUSH, {ATTR_CONTENT: "coffee"}, blocking=True
        )

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_PUSH,
            {ATTR_DEVICE_IDS: ["nonexistent"], ATTR_CONTENT: "coffee"},
            blocking=True,
        )

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_PUSH,
            {ATTR_DEVICE_NAME: "Unknown Display", ATTR_CONTENT: "coffee"},
            blocking=True,
        )

    other_entry = MockConfigEntry(domain="other_domain", data={})
    other_entry.add_to_hass(hass)
    foreign_dev = dev_reg.async_get_or_create(
        config_entry_id=other_entry.entry_id,
        identifiers={("other_domain", "x")},
        name="Foreign",
    )
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_PUSH,
            {ATTR_DEVICE_IDS: [foreign_dev.id], ATTR_CONTENT: "coffee"},
            blocking=True,
        )

    orphan_dev = dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "ghost_device")},
        name="Ghost",
    )
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_PUSH,
            {ATTR_DEVICE_IDS: [orphan_dev.id], ATTR_CONTENT: "coffee"},
            blocking=True,
        )

    # API errors surface as HomeAssistantError
    mock_client.async_push_app.side_effect = TronbytApiError(500, "boom")
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_PUSH,
            {ATTR_DEVICE_IDS: [ha_device.id], ATTR_CONTENT: "coffee"},
            blocking=True,
        )

    mock_client.async_delete_installation.side_effect = TronbytApiError(404, "missing")
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_DELETE,
            {ATTR_DEVICE_IDS: [ha_device.id], ATTR_CONTENT_ID: "movie1"},
            blocking=True,
        )

    # No loaded devices raises HomeAssistantError
    entry.runtime_data.data = {}
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_PUSH,
            {ATTR_DEVICE_IDS: [ha_device.id], ATTR_CONTENT: "coffee"},
            blocking=True,
        )


def test_service_helper_validators_and_colors() -> None:
    """Test standalone content ID, coalesce ID, and color validation helpers."""
    assert validate_content_id("abc123") is True
    assert validate_content_id(None) is False
    assert validate_content_id("a-b") is False

    assert validate_coalesce_id("ok_id-1") is True
    assert validate_coalesce_id(None) is False
    assert validate_coalesce_id("a" * 65) is False

    assert normalize_color(None, "color") is None
    assert normalize_color("#123456", "color") == "#123456"
    assert normalize_color((255, 0, 16), "color") == "ff0010"

    for bad in ("notacolor", [1, 2], ["x", 0, 0], [300, 0, 0], 12345):
        with pytest.raises(ServiceValidationError):
            normalize_color(bad, "color")
