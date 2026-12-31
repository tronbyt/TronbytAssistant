"""Service handlers for TronbytAssistant."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.util.color import color_name_to_rgb, color_rgb_to_hex

from .api import TronbytError
from .const import (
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
    DOMAIN,
)
from .coordinator import TronbytConfigEntry, TronbytCoordinator

_LOGGER = logging.getLogger(__name__)

SERVICE_PUSH = "push"
SERVICE_TEXT = "text"
SERVICE_DELETE = "delete"

DEFAULT_PUBLISH_TYPE = "foreground"
TEXT_TYPE_REGULAR = "regular"
TEXT_TYPE_TITLE = "title"
CONTENT_TYPE_BUILT_IN = "builtin"
CONTENT_TYPE_CUSTOM = "custom"

_CONTENT_ID_RE = re.compile(r"^[A-Za-z0-9]+$")
_COALESCE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def validate_content_id(input_value: Any) -> bool:
    """Return True if the content ID contains only ASCII alphanumeric characters."""
    if not isinstance(input_value, str):
        return False
    return bool(_CONTENT_ID_RE.match(input_value))


def validate_coalesce_id(input_value: Any) -> bool:
    """Return True if the coalesce ID is 1..64 alphanumeric/underscore/dash chars."""
    if not isinstance(input_value, str):
        return False
    return bool(_COALESCE_ID_RE.match(input_value))


def normalize_color(value: Any | None, field: str) -> str | None:
    """Convert a Home Assistant color selector value or name to a hex string."""
    if value is None:
        return None
    if isinstance(value, str):
        if value.startswith("#") and len(value) in (4, 7):
            return value
        try:
            value = color_name_to_rgb(value)
        except ValueError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_color_name",
                translation_placeholders={"field": field, "value": repr(value)},
            ) from err
    if isinstance(value, (list, tuple)):
        if len(value) != 3:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_color_rgb_length",
                translation_placeholders={"field": field, "value": repr(value)},
            )
        try:
            r, g, b = (int(channel) for channel in value)
        except (TypeError, ValueError) as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_color_rgb_values",
                translation_placeholders={"field": field},
            ) from err
        if not all(0 <= channel <= 255 for channel in (r, g, b)):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_color_rgb_range",
                translation_placeholders={"field": field, "value": repr(value)},
            )
        return color_rgb_to_hex(r, g, b)

    raise ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="invalid_color_type",
        translation_placeholders={"field": field},
    )


def _get_loaded_coordinators(hass: HomeAssistant) -> list[TronbytCoordinator]:
    """Return coordinators for all currently loaded TronbytAssistant entries."""
    entries: list[TronbytConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    return [
        entry.runtime_data
        for entry in entries
        if getattr(entry, "runtime_data", None) is not None
    ]


def _resolve_targets(
    hass: HomeAssistant,
    call: ServiceCall,
) -> list[tuple[TronbytCoordinator, dict[str, Any]]]:
    """Resolve service target devices to (coordinator, device_dict) pairs."""
    coordinators = _get_loaded_coordinators(hass)
    names_map: dict[str, tuple[TronbytCoordinator, dict[str, Any]]] = {}
    ids_map: dict[str, tuple[TronbytCoordinator, dict[str, Any]]] = {}

    for coordinator in coordinators:
        for device_id, device in (coordinator.data or {}).items():
            ids_map[device_id] = (coordinator, device)
            name = device.get("name")
            if isinstance(name, str) and name:
                names_map[name] = (coordinator, device)

    if not ids_map:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="no_devices_loaded",
        )

    device_reg = dr.async_get(hass)
    resolved: list[tuple[TronbytCoordinator, dict[str, Any]]] = []
    seen: set[str] = set()

    raw_ids = call.data.get(ATTR_DEVICE_IDS)
    if raw_ids:
        ids = raw_ids if isinstance(raw_ids, list) else [raw_ids]
        for ha_device_id in ids:
            entry = device_reg.async_get(ha_device_id)
            if entry is None:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="device_not_registered",
                    translation_placeholders={"device_id": str(ha_device_id)},
                )

            tronbyt_ids = [
                identifier
                for domain, identifier in entry.identifiers
                if domain == DOMAIN
            ]
            if not tronbyt_ids:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="device_not_managed",
                    translation_placeholders={"device_id": str(ha_device_id)},
                )

            matched = next(
                (ids_map[tid] for tid in tronbyt_ids if tid in ids_map),
                None,
            )
            if matched is None:
                device_label = entry.name_by_user or entry.name or str(ha_device_id)
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="device_not_available",
                    translation_placeholders={
                        "device": device_label,
                        "identifiers": ", ".join(sorted(tronbyt_ids)),
                    },
                )

            matched_id = str(matched[1]["id"])
            if matched_id not in seen:
                resolved.append(matched)
                seen.add(matched_id)

    raw_names = call.data.get(ATTR_DEVICE_NAME)
    if raw_names:
        names = raw_names if isinstance(raw_names, list) else [raw_names]
        for name in names:
            matched = names_map.get(name)
            if matched is None:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="unknown_device_name",
                    translation_placeholders={"name": str(name)},
                )
            matched_id = str(matched[1]["id"])
            if matched_id not in seen:
                resolved.append(matched)
                seen.add(matched_id)

    if not resolved:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="no_device_selected",
        )

    return resolved


def _parse_custom_arguments(raw_args: Any) -> dict[str, str]:
    """Parse key=value argument pairs provided as a list or semicolon string."""
    args = raw_args or []
    if isinstance(args, str):
        args = args.split(";")
    arguments: dict[str, str] = {}
    for pair in args:
        if not pair:
            continue
        if not isinstance(pair, str) or "=" not in pair:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_arguments",
            )
        key, value = pair.split("=", maxsplit=1)
        arguments[key] = value
    return arguments


async def _async_refresh_coordinators(
    coordinators: list[TronbytCoordinator],
) -> None:
    """Refresh each unique coordinator once."""
    seen: set[int] = set()
    unique: list[TronbytCoordinator] = []
    for coordinator in coordinators:
        if id(coordinator) not in seen:
            seen.add(id(coordinator))
            unique.append(coordinator)
    await asyncio.gather(*(coord.async_request_refresh() for coord in unique))


def async_setup_services(hass: HomeAssistant) -> None:
    """Register TronbytAssistant domain actions once during async_setup."""
    if hass.services.has_service(DOMAIN, SERVICE_PUSH):
        return

    async def _handle_push_or_text(call: ServiceCall, *, is_text: bool) -> None:
        content_id = call.data.get(ATTR_CONTENT_ID)
        coalesce_id = call.data.get(ATTR_COALESCE_ID)
        publish_type = call.data.get(ATTR_PUBLISH_TYPE, DEFAULT_PUBLISH_TYPE)
        targets = _resolve_targets(hass, call)

        if content_id is not None and content_id != "":
            content_id = str(content_id)
            if not validate_content_id(content_id):
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="invalid_content_id",
                )

        if coalesce_id is not None and coalesce_id != "":
            coalesce_id = str(coalesce_id)
            if not validate_coalesce_id(coalesce_id):
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="invalid_coalesce_id",
                )

        arguments: dict[str, Any] = {}
        if is_text:
            title = call.data.get(ATTR_TITLE_CONTENT)
            text_type = call.data.get(ATTR_TEXT_TYPE)
            if not text_type:
                text_type = TEXT_TYPE_TITLE if title else TEXT_TYPE_REGULAR
            content: Any = f"text-{text_type}"
            arguments["content"] = call.data.get(ATTR_CONTENT)
            arguments["font"] = call.data.get(ATTR_FONT)
            arguments["color"] = normalize_color(call.data.get(ATTR_COLOR), ATTR_COLOR)
            arguments["title"] = title
            arguments["titlecolor"] = normalize_color(
                call.data.get(ATTR_TITLE_COLOR),
                ATTR_TITLE_COLOR,
            )
            arguments["titlefont"] = call.data.get(ATTR_TITLE_FONT)
            arguments["background_color"] = normalize_color(
                call.data.get(ATTR_BACKGROUND_COLOR),
                ATTR_BACKGROUND_COLOR,
            )
            arguments["emoji"] = call.data.get(ATTR_EMOJI)
        else:
            content_type = call.data.get(ATTR_CONT_TYPE)
            custom_content = call.data.get(ATTR_CUSTOM_CONT)
            if not content_type:
                content_type = (
                    CONTENT_TYPE_CUSTOM if custom_content else CONTENT_TYPE_BUILT_IN
                )

            if content_type == CONTENT_TYPE_BUILT_IN:
                content = call.data.get(ATTR_CONTENT)
            elif content_type == CONTENT_TYPE_CUSTOM:
                content = custom_content
                arguments = _parse_custom_arguments(call.data.get(ATTR_ARGS))
            else:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="unsupported_content_type",
                    translation_placeholders={"content_type": str(content_type)},
                )

        if not content:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="missing_content",
            )

        body: dict[str, Any] = {
            "config": arguments,
            "app_id": content,
            "installationID": content_id,
        }
        if coalesce_id:
            body["coalesceID"] = coalesce_id
        if publish_type:
            body["publish"] = publish_type

        async def _push_one(
            coordinator: TronbytCoordinator, device: dict[str, Any]
        ) -> None:
            try:
                await coordinator.client.async_push_app(str(device["id"]), body)
            except TronbytError as err:
                _LOGGER.error("Failed pushing app to %s: %s", device["id"], err)
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="service_request_failed",
                    translation_placeholders={"error": str(err)},
                ) from err

        await asyncio.gather(*(_push_one(coord, dev) for coord, dev in targets))

        if content_id:
            await _async_refresh_coordinators([coord for coord, _ in targets])

    async def _handle_push(call: ServiceCall) -> None:
        await _handle_push_or_text(call, is_text=False)

    async def _handle_text(call: ServiceCall) -> None:
        await _handle_push_or_text(call, is_text=True)

    async def _handle_delete(call: ServiceCall) -> None:
        content_id = call.data.get(ATTR_CONTENT_ID)
        if not validate_content_id(content_id):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_content_id",
            )

        targets = _resolve_targets(hass, call)

        async def _delete_one(
            coordinator: TronbytCoordinator, device: dict[str, Any]
        ) -> None:
            try:
                await coordinator.client.async_delete_installation(
                    str(device["id"]), str(content_id)
                )
            except TronbytError as err:
                _LOGGER.error(
                    "Failed deleting installation %s on %s: %s",
                    content_id,
                    device["id"],
                    err,
                )
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="service_request_failed",
                    translation_placeholders={"error": str(err)},
                ) from err

        await asyncio.gather(*(_delete_one(coord, dev) for coord, dev in targets))
        await _async_refresh_coordinators([coord for coord, _ in targets])

    hass.services.async_register(DOMAIN, SERVICE_PUSH, _handle_push)
    hass.services.async_register(DOMAIN, SERVICE_TEXT, _handle_text)
    hass.services.async_register(DOMAIN, SERVICE_DELETE, _handle_delete)
