from __future__ import annotations

import logging
from collections.abc import Iterator

import httpx
import pytest

from stock_mates.config import Settings
from stock_mates.data.exceptions import (
    ProviderAuthError,
    ProviderDataValidationError,
    ProviderRateLimitError,
    ProviderUnavailableError,
)
from stock_mates.data.http_client import ProviderHttpClient


class CountingStream(httpx.SyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks
        self.consumed = 0

    def __iter__(self) -> Iterator[bytes]:
        for chunk in self.chunks:
            self.consumed += 1
            yield chunk


def make_client(
    transport: httpx.MockTransport,
    *,
    max_retries: int = 0,
) -> ProviderHttpClient:
    return ProviderHttpClient(
        provider="fixture",
        timeout_seconds=1.0,
        max_retries=max_retries,
        base_url="https://example.test",
        transport=transport,
    )


def test_get_json_returns_decoded_json() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))
    client = make_client(transport)

    assert client.get_json("/data") == {"ok": True}

    client.close()


def test_get_json_retries_server_errors_then_succeeds() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(500, json={"error": "temporary"})
        return httpx.Response(200, json={"ok": True})

    client = make_client(httpx.MockTransport(handler), max_retries=1)

    assert client.get_json("/data") == {"ok": True}
    assert calls == 2

    client.close()


def test_get_json_auth_error_is_not_retryable() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(401, text="secret-token-body")

    client = make_client(httpx.MockTransport(handler), max_retries=2)

    with pytest.raises(ProviderAuthError) as exc_info:
        client.get_json("/data")

    assert calls == 1
    assert exc_info.value.provider == "fixture"
    assert exc_info.value.status_code == 401
    assert exc_info.value.retryable is False
    assert "secret-token-body" not in str(exc_info.value)

    client.close()


def test_get_json_repeated_rate_limit_raises_rate_limit_error() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(429, text="raw-rate-limit-body"))
    client = make_client(transport, max_retries=1)

    with pytest.raises(ProviderRateLimitError) as exc_info:
        client.get_json("/data")

    assert exc_info.value.status_code == 429
    assert exc_info.value.retryable is True
    assert "raw-rate-limit-body" not in str(exc_info.value)

    client.close()


def test_get_json_transport_failure_raises_unavailable_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("network down", request=request)

    client = make_client(httpx.MockTransport(handler), max_retries=1)

    with pytest.raises(ProviderUnavailableError) as exc_info:
        client.get_json("/data")

    assert exc_info.value.provider == "fixture"
    assert exc_info.value.retryable is True

    client.close()


def test_get_json_invalid_json_raises_provider_data_validation_error() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text="not-json"))
    client = make_client(transport)

    with pytest.raises(ProviderDataValidationError) as exc_info:
        client.get_json("/data")

    assert exc_info.value.provider == "fixture"
    assert exc_info.value.status_code == 200
    assert "not-json" not in str(exc_info.value)

    client.close()


def test_get_json_failed_http_response_does_not_expose_raw_body() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(500, text="raw-secret-body"))
    client = make_client(transport)

    with pytest.raises(ProviderUnavailableError) as exc_info:
        client.get_json("/data")

    assert "raw-secret-body" not in str(exc_info.value)
    assert not hasattr(exc_info.value, "response_body")

    client.close()


def test_provider_http_client_works_as_context_manager() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))

    with make_client(transport) as client:
        assert client.get_json("/data") == {"ok": True}


def test_provider_http_client_from_settings_uses_provider_runtime_settings() -> None:
    settings = Settings(
        provider_timeout_seconds=2.5,
        provider_max_retries=4,
        _env_file=None,
    )
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))

    client = ProviderHttpClient.from_settings(
        settings,
        provider="fixture",
        base_url="https://example.test",
        transport=transport,
    )

    assert client.timeout_seconds == 2.5
    assert client.max_retries == 4
    assert client.get_json("/data") == {"ok": True}

    client.close()


def test_get_json_debug_logs_safe_provider_metadata(caplog) -> None:
    caplog.set_level(logging.DEBUG, logger="stock_mates.data.http_client")
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))
    client = make_client(transport)

    client.get_json(
        "/data",
        params={"symbol": "aapl", "token": "token-secret", "from": 1},
        headers={"Authorization": "Bearer auth-secret"},
    )

    logs = caplog.text
    assert "provider=fixture" in logs
    assert "endpoint=/data" in logs
    assert "symbol=AAPL" in logs
    assert "attempt=1" in logs
    assert "status_code=200" in logs
    assert "token-secret" not in logs
    assert "auth-secret" not in logs
    assert "Authorization: Bearer auth-secret" not in logs
    assert "Bearer auth-secret" not in logs
    assert "token=" not in logs
    assert "from=1" not in logs

    client.close()


def test_get_json_debug_logs_safe_error_metadata_without_response_body(caplog) -> None:
    caplog.set_level(logging.DEBUG, logger="stock_mates.data.http_client")
    transport = httpx.MockTransport(
        lambda request: httpx.Response(401, text="raw body token-secret")
    )
    client = make_client(transport)

    with pytest.raises(ProviderAuthError):
        client.get_json("/data", params={"symbol": "AAPL", "token": "token-secret"})

    logs = caplog.text
    assert "provider=fixture" in logs
    assert "endpoint=/data" in logs
    assert "symbol=AAPL" in logs
    assert "attempt=1" in logs
    assert "status_code=401" in logs
    assert "retryable=False" in logs
    assert "error_type=ProviderAuthError" in logs
    assert "raw body token-secret" not in logs
    assert "token-secret" not in logs
    assert "Authorization" not in logs
    assert "Bearer" not in logs

    client.close()


def test_get_bounded_text_rejects_declared_oversize_before_consuming_body() -> None:
    stream = CountingStream([b"secret document body"])
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            headers={"Content-Type": "text/html", "Content-Length": "101"},
            stream=stream,
        )
    )
    client = make_client(transport)

    with pytest.raises(ProviderDataValidationError, match="response content is invalid"):
        client.get_bounded_text("/filing", max_bytes=100, media_type="text/html")

    assert stream.consumed == 0
    client.close()


def test_get_bounded_text_accepts_exact_streamed_byte_limit() -> None:
    client = make_client(
        httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                headers={"Content-Type": "text/html", "Content-Length": "5"},
                content=b"12345",
            )
        )
    )

    assert client.get_bounded_text("/filing", max_bytes=5, media_type="text/html") == "12345"
    client.close()


@pytest.mark.parametrize("declared_length", [None, "2"])
def test_get_bounded_text_enforces_stream_limit_when_length_is_missing_or_understated(
    declared_length: str | None,
) -> None:
    stream = CountingStream([b"123", b"456"])
    headers = {"Content-Type": "text/html"}
    if declared_length is not None:
        headers["Content-Length"] = declared_length
    client = make_client(
        httpx.MockTransport(
            lambda request: httpx.Response(200, headers=headers, stream=stream)
        )
    )

    with pytest.raises(ProviderDataValidationError, match="response content is invalid"):
        client.get_bounded_text("/filing", max_bytes=5, media_type="text/html")

    assert stream.consumed == 2
    client.close()


def test_get_bounded_text_accepts_mixed_case_html_and_declared_charset() -> None:
    client = make_client(
        httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                headers={"Content-Type": "Text/HTML; Charset=iso-8859-1"},
                content="caf\xe9".encode("iso-8859-1"),
            )
        )
    )

    assert client.get_bounded_text("/filing", max_bytes=100, media_type="text/html") == "caf\xe9"
    client.close()


def test_get_bounded_text_accepts_any_allowed_media_type() -> None:
    client = make_client(
        httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                headers={"Content-Type": "text/xml; charset=utf-8"},
                content=b"<ownershipDocument/>",
            )
        )
    )

    assert (
        client.get_bounded_text(
            "/form4.xml",
            max_bytes=100,
            media_type=("application/xml", "text/xml"),
        )
        == "<ownershipDocument/>"
    )
    client.close()


@pytest.mark.parametrize(
    ("headers", "content"),
    [
        ({"Content-Type": "application/pdf"}, b"pdf"),
        ({"Content-Type": "text/html; charset=not-a-codec"}, b"html"),
        ({"Content-Type": "text/html; charset=utf-8"}, b"\xff"),
        ({"Content-Type": "text/html"}, b""),
    ],
)
def test_get_bounded_text_rejects_media_charset_decoding_and_empty_content_safely(
    headers: dict[str, str], content: bytes, caplog
) -> None:
    caplog.set_level(logging.DEBUG, logger="stock_mates.data.http_client")
    client = make_client(
        httpx.MockTransport(lambda request: httpx.Response(200, headers=headers, content=content))
    )

    with pytest.raises(ProviderDataValidationError, match="response content is invalid") as error:
        client.get_bounded_text("/filing", max_bytes=100, media_type="text/html")

    assert "pdf" not in str(error.value)
    assert "html" not in str(error.value)
    assert "pdf" not in caplog.text
    client.close()


@pytest.mark.parametrize("failure", ["server", "rate_limit", "timeout"])
def test_before_attempt_runs_for_every_retry(failure: str) -> None:
    attempts: list[int] = []
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls < 3:
            if failure == "timeout":
                raise httpx.ReadTimeout("private timeout detail", request=request)
            return httpx.Response(500 if failure == "server" else 429, text="private body")
        return httpx.Response(200, json={"ok": True})

    client = make_client(httpx.MockTransport(handler), max_retries=2)

    assert client.get_json("/data", before_attempt=lambda: attempts.append(calls)) == {"ok": True}
    assert attempts == [0, 1, 2]
    client.close()
