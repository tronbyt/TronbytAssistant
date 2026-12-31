"""Tests for TronbytApiClient and URL validation."""

from __future__ import annotations

import json
from typing import Any

import aiohttp
import pytest

from custom_components.tronbytassistant.api import (
    TronbytApiClient,
    TronbytApiError,
    TronbytAuthError,
    TronbytConnectionError,
    TronbytForbiddenError,
    _truncate_error,
    normalize_base_url,
)
from custom_components.tronbytassistant.const import MAX_ERROR_TEXT_LENGTH


class MockResponse:
    """Lightweight aiohttp response stand-in."""

    def __init__(
        self,
        status: int,
        payload: Any = None,
        *,
        text_body: str | None = None,
        json_exc: Exception | None = None,
    ) -> None:
        self.status = status
        self._payload = payload
        self._text_body = text_body
        self._json_exc = json_exc

    async def json(self) -> Any:
        if self._json_exc is not None:
            raise self._json_exc
        return self._payload

    async def text(self) -> str:
        if self._text_body is not None:
            return self._text_body
        return json.dumps(self._payload) if self._payload is not None else ""


class MockRequestContext:
    """Async context manager yielding a MockResponse or raising an error."""

    def __init__(
        self, response: MockResponse | None = None, exc: Exception | None = None
    ) -> None:
        self._response = response
        self._exc = exc

    async def __aenter__(self) -> MockResponse:
        if self._exc is not None:
            raise self._exc
        assert self._response is not None
        return self._response

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False


class MockSession:
    """Minimal aiohttp.ClientSession stand-in for API client tests."""

    def __init__(self) -> None:
        self.queue: list[MockRequestContext] = []
        self.calls: list[dict[str, Any]] = []

    def queue_response(self, response: MockResponse) -> None:
        self.queue.append(MockRequestContext(response=response))

    def queue_exception(self, exc: Exception) -> None:
        self.queue.append(MockRequestContext(exc=exc))

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
    ) -> MockRequestContext:
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": headers,
                "json": json,
                "params": params,
            }
        )
        if not self.queue:
            raise AssertionError(f"Unexpected {method} {url}")
        return self.queue.pop(0)


def test_normalize_base_url_valid_and_invalid() -> None:
    """Verify URL normalization and scheme/credential/query restrictions."""
    assert normalize_base_url("https://example.com/") == "https://example.com"
    assert (
        normalize_base_url("  HTTP://Example.COM:8000/base/ ")
        == "http://Example.COM:8000/base"
    )

    for bad in (
        None,
        "",
        "   ",
        "example.com",
        "ftp://example.com",
        "file:///etc/passwd",
        "http://",
        "https://user:pass@example.com",
        "https://user@example.com",
        "https://example.com?foo=bar",
        "https://example.com#section",
    ):
        with pytest.raises(ValueError):
            normalize_base_url(bad)


def test_truncate_error() -> None:
    """Long raw server error bodies should be bounded."""
    short = "  boom  "
    assert _truncate_error(short) == "boom"

    long_text = "x" * (MAX_ERROR_TEXT_LENGTH + 50)
    truncated = _truncate_error(long_text)
    assert len(truncated) == MAX_ERROR_TEXT_LENGTH + 3
    assert truncated.endswith("...")


@pytest.mark.asyncio
async def test_api_client_endpoints_and_quoting() -> None:
    """Verify every REST endpoint, auth header, and path segment quoting."""
    session = MockSession()
    client: Any = TronbytApiClient(
        session,  # type: ignore[arg-type]
        "https://api.example/",
        "secret-token",
    )
    assert client.base_url == "https://api.example"

    session.queue_response(MockResponse(200, {"devices": [{"id": "dev/1"}]}))
    devices = await client.async_get_devices()
    assert devices == [{"id": "dev/1"}]
    assert session.calls[-1]["url"] == "https://api.example/v0/devices"
    assert session.calls[-1]["headers"]["Authorization"] == "Bearer secret-token"

    session.queue_response(MockResponse(200, {"installations": [{"id": "i1"}]}))
    installs = await client.async_get_installations("dev/1")
    assert installs == [{"id": "i1"}]
    assert session.calls[-1]["url"] == (
        "https://api.example/v0/devices/dev%2F1/installations"
    )

    session.queue_response(MockResponse(200, {"id": "dev/1", "brightness": 50}))
    patched = await client.async_patch_device("dev/1", {"brightness": 50})
    assert patched["brightness"] == 50
    assert session.calls[-1]["headers"]["Content-Type"] == "application/json"

    session.queue_response(MockResponse(200, {"id": "i/1", "enabled": True}))
    inst_patched = await client.async_patch_installation(
        "dev/1", "i/1", {"enabled": True}
    )
    assert inst_patched["enabled"] is True
    assert session.calls[-1]["url"] == (
        "https://api.example/v0/devices/dev%2F1/installations/i%2F1"
    )

    session.queue_response(MockResponse(200, text_body=""))
    await client.async_reboot_device("dev1")
    assert session.calls[-1]["method"] == "POST"
    assert session.calls[-1]["url"] == "https://api.example/v0/devices/dev1/reboot"

    session.queue_response(MockResponse(202, text_body=""))
    await client.async_trigger_ota("dev1", version="v1.2.3", force=True)
    assert session.calls[-1]["json"] == {"version": "v1.2.3", "force": True}

    session.queue_response(MockResponse(200, {"version": "v1.2.3", "body": "notes"}))
    notes = await client.async_get_firmware_release_notes("dev1", "v1.2.3")
    assert notes == {"version": "v1.2.3", "body": "notes"}
    assert session.calls[-1]["params"] == {"version": "v1.2.3"}

    session.queue_response(MockResponse(404, {"error": "not found"}))
    assert await client.async_get_firmware_release_notes("dev1", "v0.0.0") is None

    session.queue_response(MockResponse(200, text_body="ok"))
    await client.async_update_firmware_settings("dev1", {"apMode": False})
    assert session.calls[-1]["json"] == {"apMode": False}

    session.queue_response(MockResponse(200, text_body="ok"))
    await client.async_push_app("dev1", {"app_id": "coffee"})
    assert session.calls[-1]["url"] == "https://api.example/v0/devices/dev1/push_app"

    session.queue_response(MockResponse(200, text_body="ok"))
    await client.async_delete_installation("dev1", "c1")
    assert session.calls[-1]["method"] == "DELETE"
    assert session.calls[-1]["url"] == (
        "https://api.example/v0/devices/dev1/installations/c1"
    )


@pytest.mark.asyncio
async def test_api_client_error_mapping() -> None:
    """Verify HTTP status codes, network/timeout errors, and malformed payloads."""
    session = MockSession()
    client = TronbytApiClient(
        session,  # type: ignore[arg-type]
        "https://api.example",
        "token",
    )

    session.queue_response(MockResponse(401, {"error": "unauthorized"}))
    with pytest.raises(TronbytAuthError):
        await client.async_get_devices()

    session.queue_response(MockResponse(403, text_body="device key rejected"))
    with pytest.raises(TronbytForbiddenError, match="device key rejected"):
        await client.async_trigger_ota("dev1")

    session.queue_response(MockResponse(500, text_body="server error"))
    with pytest.raises(TronbytApiError) as exc_info:
        await client.async_get_devices()
    assert exc_info.value.status == 500
    assert "server error" in str(exc_info.value)

    session.queue_response(MockResponse(200, json_exc=ValueError("bad json")))
    with pytest.raises(TronbytConnectionError, match="Invalid JSON"):
        await client.async_get_devices()

    session.queue_exception(aiohttp.ClientError("connection reset"))
    with pytest.raises(TronbytConnectionError, match="connection reset"):
        await client.async_get_devices()

    session.queue_exception(TimeoutError())
    with pytest.raises(TronbytConnectionError):
        await client.async_get_devices()

    # Non-mapping or wrong field types
    session.queue_response(MockResponse(200, ["not-a-dict"]))
    with pytest.raises(TronbytConnectionError):
        await client.async_get_devices()

    session.queue_response(MockResponse(200, {"devices": "not-a-list"}))
    with pytest.raises(TronbytConnectionError):
        await client.async_get_devices()

    session.queue_response(MockResponse(200, {"devices": None}))
    assert await client.async_get_devices() == []

    session.queue_response(MockResponse(200, ["not-a-dict"]))
    with pytest.raises(TronbytConnectionError):
        await client.async_get_installations("dev1")

    session.queue_response(MockResponse(200, {"installations": "bad"}))
    with pytest.raises(TronbytConnectionError):
        await client.async_get_installations("dev1")

    session.queue_response(MockResponse(200, {"installations": None}))
    assert await client.async_get_installations("dev1") == []

    session.queue_response(MockResponse(200, ["not-a-dict"]))
    with pytest.raises(TronbytConnectionError):
        await client.async_patch_device("dev1", {})

    session.queue_response(MockResponse(200, ["not-a-dict"]))
    with pytest.raises(TronbytConnectionError):
        await client.async_patch_installation("dev1", "i1", {})

    session.queue_response(MockResponse(200, ["not-a-dict"]))
    assert await client.async_get_firmware_release_notes("dev1") is None
