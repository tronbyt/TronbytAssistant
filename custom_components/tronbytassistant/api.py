"""Async HTTP client for the Tronbyt server API."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, urlparse

import aiohttp

from .const import MAX_ERROR_TEXT_LENGTH, REQUEST_TIMEOUT


class TronbytError(Exception):
    """Base error for Tronbyt API failures."""


class TronbytAuthError(TronbytError):
    """Authentication failed (HTTP 401)."""


class TronbytForbiddenError(TronbytError):
    """Authenticated caller lacks permission (HTTP 403)."""


class TronbytConnectionError(TronbytError):
    """Network, timeout, or invalid response payload error."""


class TronbytApiError(TronbytError):
    """Unexpected HTTP error status from the Tronbyt server."""

    def __init__(self, status: int, detail: str) -> None:
        self.status = status
        self.detail = detail
        super().__init__(f"HTTP {status}: {detail}" if detail else f"HTTP {status}")


def normalize_base_url(url: str | None) -> str:
    """Validate and normalize a Tronbyt server base URL.

    Only http and https URLs without embedded credentials, query strings,
    or fragments are accepted.
    """
    if not isinstance(url, str):
        raise ValueError("Base URL must be a string")
    stripped = url.strip()
    if not stripped:
        raise ValueError("Base URL cannot be empty")
    parsed = urlparse(stripped)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ValueError("Base URL scheme must be http or https")
    if not parsed.netloc or not parsed.hostname:
        raise ValueError("Base URL must include a host")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Base URL must not contain embedded credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("Base URL must not contain query parameters or fragments")
    path = parsed.path.rstrip("/")
    return f"{scheme}://{parsed.netloc}{path}"


def _truncate_error(text: str) -> str:
    """Trim and bound raw server error text before logging or surfacing."""
    cleaned = text.strip()
    if len(cleaned) > MAX_ERROR_TEXT_LENGTH:
        return f"{cleaned[:MAX_ERROR_TEXT_LENGTH]}..."
    return cleaned


def _quote_segment(segment: str) -> str:
    """Percent-encode a single URL path segment."""
    return quote(segment, safe="")


class TronbytApiClient:
    """Thin async client wrapping Tronbyt v0 REST endpoints."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        base_url: str,
        token: str,
        timeout: float = REQUEST_TIMEOUT,
    ) -> None:
        self._session = session
        self._base_url = normalize_base_url(base_url)
        self._token = token
        self._timeout = timeout

    @property
    def base_url(self) -> str:
        """Return the normalized base URL."""
        return self._base_url

    def _headers(self, content_type: str | None = None) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
        }
        if content_type:
            headers["Content-Type"] = content_type
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_data: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
        expected_statuses: tuple[int, ...] = (200,),
        expect_json: bool = True,
        allow_404: bool = False,
    ) -> Any:
        url = f"{self._base_url}{path}"
        content_type = "application/json" if json_data is not None else None
        headers = self._headers(content_type)

        try:
            async with (
                asyncio.timeout(self._timeout),
                self._session.request(
                    method,
                    url,
                    headers=headers,
                    json=json_data,
                    params=params,
                ) as response,
            ):
                if response.status == 401:
                    raise TronbytAuthError("Invalid Tronbyt API key.")
                if response.status == 403:
                    detail = _truncate_error(await response.text())
                    raise TronbytForbiddenError(detail or "Forbidden")
                if allow_404 and response.status == 404:
                    return None
                if response.status not in expected_statuses:
                    detail = _truncate_error(await response.text())
                    raise TronbytApiError(response.status, detail)
                if not expect_json:
                    return None
                try:
                    return await response.json()
                except (aiohttp.ContentTypeError, ValueError) as err:
                    raise TronbytConnectionError(
                        "Invalid JSON response from Tronbyt server."
                    ) from err
        except (aiohttp.ClientError, TimeoutError) as err:
            raise TronbytConnectionError(
                f"Error communicating with Tronbyt server: {err}"
            ) from err

    async def async_get_devices(self) -> list[dict[str, Any]]:
        """Fetch all devices from GET /v0/devices."""
        payload = await self._request("GET", "/v0/devices")
        if not isinstance(payload, Mapping):
            raise TronbytConnectionError("Unexpected device list response.")
        devices = payload.get("devices")
        if devices is None:
            return []
        if not isinstance(devices, list):
            raise TronbytConnectionError("Unexpected devices field in response.")
        return [item for item in devices if isinstance(item, dict)]

    async def async_get_installations(self, device_id: str) -> list[dict[str, Any]]:
        """Fetch installations for a device from GET /v0/devices/{id}/installations."""
        payload = await self._request(
            "GET", f"/v0/devices/{_quote_segment(device_id)}/installations"
        )
        if not isinstance(payload, Mapping):
            raise TronbytConnectionError("Unexpected installations response.")
        installations = payload.get("installations")
        if installations is None:
            return []
        if not isinstance(installations, list):
            raise TronbytConnectionError("Unexpected installations field in response.")
        return [item for item in installations if isinstance(item, dict)]

    async def async_patch_device(
        self, device_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Update device properties via PATCH /v0/devices/{id}."""
        data = await self._request(
            "PATCH",
            f"/v0/devices/{_quote_segment(device_id)}",
            json_data=payload,
        )
        if not isinstance(data, dict):
            raise TronbytConnectionError("Unexpected device update response.")
        return data

    async def async_patch_installation(
        self, device_id: str, installation_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Update an installation via PATCH /v0/devices/{id}/installations/{inst}."""
        data = await self._request(
            "PATCH",
            (
                f"/v0/devices/{_quote_segment(device_id)}"
                f"/installations/{_quote_segment(installation_id)}"
            ),
            json_data=payload,
        )
        if not isinstance(data, dict):
            raise TronbytConnectionError("Unexpected installation update response.")
        return data

    async def async_reboot_device(self, device_id: str) -> None:
        """Reboot a device via POST /v0/devices/{id}/reboot."""
        await self._request(
            "POST",
            f"/v0/devices/{_quote_segment(device_id)}/reboot",
            expect_json=False,
        )

    async def async_trigger_ota(
        self,
        device_id: str,
        *,
        version: str | None = None,
        force: bool = False,
    ) -> None:
        """Trigger a firmware OTA update via POST /v0/devices/{id}/ota."""
        payload: dict[str, Any] = {}
        if version:
            payload["version"] = version
        if force:
            payload["force"] = True
        await self._request(
            "POST",
            f"/v0/devices/{_quote_segment(device_id)}/ota",
            json_data=payload,
            expected_statuses=(200, 202),
            expect_json=False,
        )

    async def async_get_firmware_release_notes(
        self, device_id: str, version: str | None = None
    ) -> dict[str, Any] | None:
        """Fetch cached firmware release notes (returns None on 404)."""
        params = {"version": version} if version else None
        data = await self._request(
            "GET",
            f"/v0/devices/{_quote_segment(device_id)}/firmware/release_notes",
            params=params,
            allow_404=True,
        )
        if data is None:
            return None
        return data if isinstance(data, dict) else None

    async def async_update_firmware_settings(
        self, device_id: str, payload: dict[str, Any]
    ) -> None:
        """Update device firmware settings via POST /v0/devices/{id}/update_firmware_settings."""
        await self._request(
            "POST",
            f"/v0/devices/{_quote_segment(device_id)}/update_firmware_settings",
            json_data=payload,
            expect_json=False,
        )

    async def async_push_app(self, device_id: str, payload: dict[str, Any]) -> None:
        """Push an app or text payload via POST /v0/devices/{id}/push_app."""
        await self._request(
            "POST",
            f"/v0/devices/{_quote_segment(device_id)}/push_app",
            json_data=payload,
            expect_json=False,
        )

    async def async_delete_installation(
        self, device_id: str, installation_id: str
    ) -> None:
        """Delete an installation via DELETE /v0/devices/{id}/installations/{inst}."""
        await self._request(
            "DELETE",
            (
                f"/v0/devices/{_quote_segment(device_id)}"
                f"/installations/{_quote_segment(installation_id)}"
            ),
            json_data={},
            expect_json=False,
        )
