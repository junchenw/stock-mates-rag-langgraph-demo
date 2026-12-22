from __future__ import annotations

import codecs
import logging
from collections.abc import Mapping, Sequence
from email.message import Message
from typing import Any, Callable, Self

import httpx

from stock_mates.config import Settings
from stock_mates.data.exceptions import (
    ProviderAuthError,
    ProviderDataValidationError,
    ProviderError,
    ProviderRateLimitError,
    ProviderUnavailableError,
)

logger = logging.getLogger(__name__)


class ProviderHttpClient:
    def __init__(
        self,
        *,
        provider: str,
        timeout_seconds: float,
        max_retries: int,
        base_url: str | None = None,
        headers: Mapping[str, str] | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.provider = provider
        self.timeout_seconds = timeout_seconds
        self.max_retries = max(0, max_retries)
        self._client = httpx.Client(
            base_url=base_url or "",
            headers=dict(headers or {}),
            timeout=timeout_seconds,
            transport=transport,
        )

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        provider: str,
        base_url: str | None = None,
        headers: Mapping[str, str] | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> ProviderHttpClient:
        return cls(
            provider=provider,
            timeout_seconds=settings.provider_timeout_seconds,
            max_retries=settings.provider_max_retries,
            base_url=base_url,
            headers=headers,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        self.close()

    def get_json(
        self,
        url: str,
        *,
        params: Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
        before_attempt: Callable[[], None] | None = None,
        max_retries: int | None = None,
    ) -> Any:
        response = self._request_with_retries(
            url,
            params=params,
            headers=headers,
            before_attempt=before_attempt,
            max_retries=max_retries,
        )
        try:
            return response.json()
        except ValueError as exc:
            raise ProviderDataValidationError(
                "Provider returned invalid JSON.",
                provider=self.provider,
                status_code=response.status_code,
                retryable=False,
            ) from exc

    def get_bounded_text(
        self,
        url: str,
        *,
        max_bytes: int,
        media_type: str | Sequence[str],
        params: Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
        before_attempt: Callable[[], None] | None = None,
        reject_redirects: bool = False,
    ) -> str:
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        allowed_media_types = (
            (media_type,)
            if isinstance(media_type, str)
            else tuple(media_type)
        )
        if not allowed_media_types:
            raise ValueError("media_type must not be empty")
        allowed = {item.casefold() for item in allowed_media_types}

        def read(response: httpx.Response) -> str:
            if reject_redirects and response.is_redirect:
                raise self._invalid_content_error(response.status_code)
            try:
                declared = response.headers.get("content-length")
                if declared is not None and int(declared) > max_bytes:
                    raise ValueError
                message = Message()
                message["content-type"] = response.headers.get("content-type", "")
                if message.get_content_type().casefold() not in allowed:
                    raise ValueError
                charset = message.get_param("charset") or "utf-8"
                codec = codecs.lookup(charset).name
            except (LookupError, TypeError, ValueError):
                raise self._invalid_content_error(response.status_code) from None

            chunks: list[bytes] = []
            total = 0
            for chunk in response.iter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    raise self._invalid_content_error(response.status_code)
                chunks.append(chunk)
            payload = b"".join(chunks)
            if not payload:
                raise self._invalid_content_error(response.status_code)
            try:
                return payload.decode(codec, errors="strict")
            except UnicodeDecodeError:
                raise self._invalid_content_error(response.status_code) from None

        return self._request_with_retries(
            url,
            params=params,
            headers=headers,
            before_attempt=before_attempt,
            response_reader=read,
        )

    def _invalid_content_error(self, status_code: int) -> ProviderDataValidationError:
        return ProviderDataValidationError(
            "Provider response content is invalid.",
            provider=self.provider,
            status_code=status_code,
            retryable=False,
        )

    def _request_with_retries(
        self,
        url: str,
        *,
        params: Mapping[str, object] | None,
        headers: Mapping[str, str] | None,
        before_attempt: Callable[[], None] | None = None,
        response_reader: Callable[[httpx.Response], Any] | None = None,
        max_retries: int | None = None,
    ) -> Any:
        attempts = (self.max_retries if max_retries is None else max(0, max_retries)) + 1
        last_error: ProviderError | None = None

        for attempt in range(attempts):
            attempt_number = attempt + 1
            endpoint = _endpoint_path(url)
            symbol = _safe_symbol(params)
            if before_attempt is not None:
                before_attempt()
            logger.debug(
                "provider_http_request provider=%s endpoint=%s symbol=%s attempt=%s",
                self.provider,
                endpoint,
                symbol,
                attempt_number,
            )
            try:
                with self._client.stream(
                    "GET",
                    url,
                    params=params,
                    headers=headers,
                ) as response:
                    result = self._handle_response(
                        response,
                        endpoint=endpoint,
                        symbol=symbol,
                        attempt_number=attempt_number,
                        response_reader=response_reader,
                    )
                    return result
            except httpx.TimeoutException as exc:
                last_error = ProviderUnavailableError(
                    "Provider request timed out.",
                    provider=self.provider,
                    retryable=True,
                )
                _log_provider_error(
                    provider=self.provider,
                    endpoint=endpoint,
                    symbol=symbol,
                    attempt=attempt_number,
                    status_code=None,
                    error=last_error,
                )
                if attempt < attempts - 1:
                    continue
                raise last_error from exc
            except httpx.TransportError as exc:
                last_error = ProviderUnavailableError(
                    "Provider request failed.",
                    provider=self.provider,
                    retryable=True,
                )
                _log_provider_error(
                    provider=self.provider,
                    endpoint=endpoint,
                    symbol=symbol,
                    attempt=attempt_number,
                    status_code=None,
                    error=last_error,
                )
                if attempt < attempts - 1:
                    continue
                raise last_error from exc
            except (ProviderRateLimitError, ProviderUnavailableError) as error:
                last_error = error
                if attempt < attempts - 1:
                    continue
                raise

        if last_error is not None:
            raise last_error
        raise ProviderUnavailableError("Provider request failed.", provider=self.provider, retryable=True)

    def _handle_response(
        self,
        response: httpx.Response,
        *,
        endpoint: str,
        symbol: str | None,
        attempt_number: int,
        response_reader: Callable[[httpx.Response], Any] | None,
    ) -> Any:
        error: ProviderError | None = None
        if response.status_code in {401, 403}:
            error = ProviderAuthError(
                "Provider authentication failed.",
                provider=self.provider,
                status_code=response.status_code,
                retryable=False,
            )
        elif response.status_code == 429:
            error = ProviderRateLimitError(
                "Provider rate limit exceeded.",
                provider=self.provider,
                status_code=response.status_code,
                retryable=True,
            )
        elif 500 <= response.status_code <= 599:
            error = ProviderUnavailableError(
                "Provider service is unavailable.",
                provider=self.provider,
                status_code=response.status_code,
                retryable=True,
            )
        elif response.is_error:
            error = ProviderError(
                "Provider request failed.",
                provider=self.provider,
                status_code=response.status_code,
                retryable=False,
            )
        if error is not None:
            _log_provider_error(
                provider=self.provider,
                endpoint=endpoint,
                symbol=symbol,
                attempt=attempt_number,
                status_code=response.status_code,
                error=error,
            )
            raise error
        logger.debug(
            "provider_http_response provider=%s endpoint=%s symbol=%s attempt=%s status_code=%s",
            self.provider,
            endpoint,
            symbol,
            attempt_number,
            response.status_code,
        )
        if response_reader is not None:
            return response_reader(response)
        response.read()
        return response


def _endpoint_path(url: str) -> str:
    try:
        path = httpx.URL(url).path
    except Exception:
        return "unknown"
    return path or "/"


def _safe_symbol(params: Mapping[str, object] | None) -> str | None:
    if params is None:
        return None
    symbol = params.get("symbol")
    if symbol is None:
        return None
    return str(symbol).strip().upper() or None


def _log_provider_error(
    *,
    provider: str,
    endpoint: str,
    symbol: str | None,
    attempt: int,
    status_code: int | None,
    error: ProviderError,
) -> None:
    logger.debug(
        "provider_http_error provider=%s endpoint=%s symbol=%s attempt=%s status_code=%s retryable=%s error_type=%s",
        provider,
        endpoint,
        symbol,
        attempt,
        status_code,
        error.retryable,
        error.__class__.__name__,
    )
