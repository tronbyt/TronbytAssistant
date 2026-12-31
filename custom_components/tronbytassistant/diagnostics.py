"""Diagnostics support for TronbytAssistant."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_TOKEN
from .coordinator import TronbytConfigEntry

TO_REDACT: set[str] = {
    CONF_TOKEN,
    "mac_address",
    "ssid",
    "syslog_addr",
    "image_url",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: TronbytConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for a TronbytAssistant config entry."""
    coordinator = entry.runtime_data
    return {
        "entry": {
            "title": entry.title,
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": async_redact_data(dict(entry.options), TO_REDACT),
        },
        "devices": async_redact_data(coordinator.data or {}, TO_REDACT),
    }
