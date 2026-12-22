from __future__ import annotations


class ProviderError(Exception):
    """Base exception for provider-layer failures with safe metadata only."""

    def __init__(
        self,
        message: str,
        *,
        provider: str | None = None,
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code
        self.retryable = retryable


class ProviderAuthError(ProviderError):
    pass


class ProviderRateLimitError(ProviderError):
    pass


class ProviderUnavailableError(ProviderError):
    pass


class ProviderDataValidationError(ProviderError):
    pass


class FilingInventoryError(ValueError):
    """SEC inventory failure carrying an allowlisted disclosure reason."""
