"""Tests for TronbytAssistant config, import, reauth, reconfigure, and options flows."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.config_entries import (
    SOURCE_IMPORT,
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    SOURCE_USER,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
import voluptuous as vol

from custom_components.tronbytassistant.api import (
    TronbytAuthError,
    TronbytConnectionError,
    normalize_base_url,
)
from custom_components.tronbytassistant.config_flow import (
    CannotConnect,
    InvalidAuth,
    NoDevicesFound,
    validate_input,
)
from custom_components.tronbytassistant.const import (
    CONF_API_URL,
    CONF_TOKEN,
    CONF_VERIFY_SSL,
    DOMAIN,
)


def _get_suggested_value(schema: vol.Schema, field: str) -> Any:
    for key in schema.schema:
        if getattr(key, "schema", None) == field:
            description = getattr(key, "description", None) or {}
            if "suggested_value" in description:
                return description["suggested_value"]
            default = getattr(key, "default", None)
            if default is None:
                return None
            if callable(default):
                return default()
            return default
    raise AssertionError(f"Field {field} not present in schema")


@pytest.mark.asyncio
async def test_validate_input_paths(hass: HomeAssistant) -> None:
    """Exercise validate_input success and exception translations."""
    mock_client = MagicMock()
    mock_client.async_get_devices = AsyncMock(
        return_value=[{"id": "dev1", "displayName": "Living Room"}, {"no_id": True}]
    )
    with patch(
        "custom_components.tronbytassistant.config_flow.TronbytApiClient",
        return_value=mock_client,
    ):
        result = await validate_input(
            hass,
            {CONF_API_URL: "https://example.com/", CONF_TOKEN: "tok"},
        )
    assert result == [{"id": "dev1", "name": "Living Room"}]

    mock_client.async_get_devices = AsyncMock(side_effect=TronbytAuthError("bad"))
    with (
        patch(
            "custom_components.tronbytassistant.config_flow.TronbytApiClient",
            return_value=mock_client,
        ),
        pytest.raises(InvalidAuth),
    ):
        await validate_input(
            hass, {CONF_API_URL: "https://example.com", CONF_TOKEN: "bad"}
        )

    mock_client.async_get_devices = AsyncMock(
        side_effect=TronbytConnectionError("down")
    )
    with (
        patch(
            "custom_components.tronbytassistant.config_flow.TronbytApiClient",
            return_value=mock_client,
        ),
        pytest.raises(CannotConnect),
    ):
        await validate_input(
            hass, {CONF_API_URL: "https://example.com", CONF_TOKEN: "tok"}
        )

    mock_client.async_get_devices = AsyncMock(return_value=[])
    with (
        patch(
            "custom_components.tronbytassistant.config_flow.TronbytApiClient",
            return_value=mock_client,
        ),
        pytest.raises(NoDevicesFound),
    ):
        await validate_input(
            hass, {CONF_API_URL: "https://example.com", CONF_TOKEN: "tok"}
        )

    mock_client.async_get_devices = AsyncMock(return_value=[{"name": "Missing ID"}])
    with (
        patch(
            "custom_components.tronbytassistant.config_flow.TronbytApiClient",
            return_value=mock_client,
        ),
        pytest.raises(NoDevicesFound),
    ):
        await validate_input(
            hass, {CONF_API_URL: "https://example.com", CONF_TOKEN: "tok"}
        )


@pytest.mark.asyncio
async def test_user_flow_success_normalizes_url(hass: HomeAssistant) -> None:
    """Validate that a user initiated flow succeeds and saves normalized URL."""
    device_payload = [{"id": "961adee8", "name": "Living Room"}]
    with patch(
        "custom_components.tronbytassistant.config_flow.validate_input",
        return_value=device_payload,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_USER},
            data={CONF_API_URL: "https://example.com/", CONF_TOKEN: "secret"},
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "example.com"
    assert result["data"][CONF_API_URL] == "https://example.com"
    assert result["data"][CONF_TOKEN] == "secret"
    assert result["data"][CONF_VERIFY_SSL] is True


@pytest.mark.asyncio
async def test_user_flow_rejects_bad_url(hass: HomeAssistant) -> None:
    """Ensure invalid URLs surface an error on the form."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_USER},
        data={CONF_API_URL: "example.com", CONF_TOKEN: "secret"},
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"]["base"] == "invalid_url"

    schema = result["data_schema"]
    assert _get_suggested_value(schema, CONF_API_URL) == "example.com"
    assert _get_suggested_value(schema, CONF_TOKEN) == "secret"
    assert _get_suggested_value(schema, CONF_VERIFY_SSL) is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exc", "expected_error"),
    [
        (InvalidAuth, "invalid_api_key"),
        (CannotConnect, "cannot_connect"),
        (NoDevicesFound, "no_devices_found"),
    ],
)
async def test_user_flow_errors(
    hass: HomeAssistant, exc: type[Exception], expected_error: str
) -> None:
    """Ensure validation errors surface cleanly and preserve inputs."""
    with patch(
        "custom_components.tronbytassistant.config_flow.validate_input",
        side_effect=exc,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_USER},
            data={
                CONF_API_URL: "https://example.com",
                CONF_TOKEN: "tok",
                CONF_VERIFY_SSL: False,
            },
        )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"]["base"] == expected_error
    schema = result["data_schema"]
    assert _get_suggested_value(schema, CONF_API_URL) == "https://example.com"
    assert _get_suggested_value(schema, CONF_VERIFY_SSL) is False


@pytest.mark.asyncio
async def test_import_flow_success_and_aborts(hass: HomeAssistant) -> None:
    """Validate YAML import flow success and abort branches."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_IMPORT},
        data={CONF_API_URL: "invalid-url", CONF_TOKEN: "secret"},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "invalid_import"

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_IMPORT},
        data={CONF_API_URL: "https://example.com", CONF_TOKEN: ""},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "invalid_import"

    for exc, reason in (
        (InvalidAuth, "invalid_api_key"),
        (NoDevicesFound, "no_devices_found"),
        (CannotConnect, "cannot_connect"),
    ):
        with patch(
            "custom_components.tronbytassistant.config_flow.validate_input",
            side_effect=exc,
        ):
            result = await hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": SOURCE_IMPORT},
                data={CONF_API_URL: "https://example.com", CONF_TOKEN: "secret"},
            )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == reason

    with patch(
        "custom_components.tronbytassistant.config_flow.validate_input",
        return_value=[{"id": "961adee8", "name": "Living Room"}],
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_IMPORT},
            data={CONF_API_URL: "https://example.com/api/", CONF_TOKEN: "secret"},
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_API_URL] == "https://example.com/api"
    assert result["data"][CONF_VERIFY_SSL] is True


@pytest.mark.asyncio
async def test_reauth_flow(hass: HomeAssistant) -> None:
    """Verify reauthentication updates the API key and triggers reload."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        data={
            CONF_API_URL: "https://example.com",
            CONF_TOKEN: "expired_token",
            CONF_VERIFY_SSL: True,
        },
    )
    entry.add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_REAUTH, "entry_id": entry.entry_id},
        data=entry.data,
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"

    for exc, expected_error in (
        (InvalidAuth, "invalid_api_key"),
        (CannotConnect, "cannot_connect"),
        (NoDevicesFound, "no_devices_found"),
    ):
        with patch(
            "custom_components.tronbytassistant.config_flow.validate_input",
            side_effect=exc,
        ):
            err_result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                user_input={CONF_TOKEN: "bad"},
            )
        assert err_result["type"] is FlowResultType.FORM
        assert err_result["errors"]["base"] == expected_error

    with (
        patch(
            "custom_components.tronbytassistant.config_flow.validate_input",
            return_value=[{"id": "dev1", "name": "Device 1"}],
        ),
        patch.object(hass.config_entries, "async_reload", return_value=True) as reload,
    ):
        ok_result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={CONF_TOKEN: "fresh_token"},
        )

    assert ok_result["type"] is FlowResultType.ABORT
    assert ok_result["reason"] == "reauth_successful"
    assert entry.data[CONF_TOKEN] == "fresh_token"
    reload.assert_awaited_once_with(entry.entry_id)


@pytest.mark.asyncio
async def test_reconfigure_flow(hass: HomeAssistant) -> None:
    """Verify reconfigure flow validates, normalizes URL, updates title, and reloads."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        title="example.com",
        data={
            CONF_API_URL: "https://example.com",
            CONF_TOKEN: "old_token",
            CONF_VERIFY_SSL: True,
        },
    )
    entry.add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    bad_url = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={
            CONF_API_URL: "ftp://bad.local",
            CONF_TOKEN: "tok",
            CONF_VERIFY_SSL: True,
        },
    )
    assert bad_url["type"] is FlowResultType.FORM
    assert bad_url["errors"]["base"] == "invalid_url"

    for exc, expected_error in (
        (InvalidAuth, "invalid_api_key"),
        (CannotConnect, "cannot_connect"),
        (NoDevicesFound, "no_devices_found"),
    ):
        with patch(
            "custom_components.tronbytassistant.config_flow.validate_input",
            side_effect=exc,
        ):
            err_result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                user_input={
                    CONF_API_URL: "https://new.example.com",
                    CONF_TOKEN: "tok",
                    CONF_VERIFY_SSL: False,
                },
            )
        assert err_result["type"] is FlowResultType.FORM
        assert err_result["errors"]["base"] == expected_error

    with (
        patch(
            "custom_components.tronbytassistant.config_flow.validate_input",
            return_value=[{"id": "dev1", "name": "Device 1"}],
        ),
        patch.object(hass.config_entries, "async_reload", return_value=True) as reload,
    ):
        ok_result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={
                CONF_API_URL: "https://new.example.com/",
                CONF_TOKEN: "new_token",
                CONF_VERIFY_SSL: False,
            },
        )

    assert ok_result["type"] is FlowResultType.ABORT
    assert ok_result["reason"] == "reconfigure_successful"
    assert entry.title == "new.example.com"
    assert entry.data[CONF_API_URL] == "https://new.example.com"
    assert entry.data[CONF_TOKEN] == "new_token"
    assert entry.data[CONF_VERIFY_SSL] is False
    reload.assert_awaited_once_with(entry.entry_id)


@pytest.mark.asyncio
async def test_options_flow_updates_and_reloads(hass: HomeAssistant) -> None:
    """Test the options flow validates errors, normalizes URL, and schedules reload."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_API_URL: "https://example.com",
            CONF_TOKEN: "old_token",
            CONF_VERIFY_SSL: True,
        },
    )
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"

    bad_url = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input={
            CONF_API_URL: "not-a-url",
            CONF_TOKEN: "new_token",
            CONF_VERIFY_SSL: False,
        },
    )
    assert bad_url["errors"]["base"] == "invalid_url"

    for exc, expected_error in (
        (InvalidAuth, "invalid_api_key"),
        (CannotConnect, "cannot_connect"),
        (NoDevicesFound, "no_devices_found"),
    ):
        with patch(
            "custom_components.tronbytassistant.config_flow.validate_input",
            side_effect=exc,
        ):
            err_result = await hass.config_entries.options.async_configure(
                result["flow_id"],
                user_input={
                    CONF_API_URL: "https://new.example.com",
                    CONF_TOKEN: "new_token",
                    CONF_VERIFY_SSL: False,
                },
            )
        assert err_result["errors"]["base"] == expected_error

    with (
        patch(
            "custom_components.tronbytassistant.config_flow.validate_input",
            return_value=[{"id": "dev1", "name": "Device 1"}],
        ),
        patch.object(hass.config_entries, "async_schedule_reload") as schedule_reload,
    ):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input={
                CONF_API_URL: "https://new.example.com/",
                CONF_TOKEN: "new_token",
                CONF_VERIFY_SSL: False,
            },
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.title == "new.example.com"
    assert entry.data[CONF_API_URL] == "https://new.example.com"
    assert entry.data[CONF_TOKEN] == "new_token"
    assert entry.data[CONF_VERIFY_SSL] is False
    schedule_reload.assert_called_once_with(entry.entry_id)


def test_normalize_base_url_helper() -> None:
    """Verify URL normalization accepts http/https and strips trailing slashes."""
    assert normalize_base_url("https://example.com/") == "https://example.com"
    assert normalize_base_url("https://example.com/base/") == "https://example.com/base"
