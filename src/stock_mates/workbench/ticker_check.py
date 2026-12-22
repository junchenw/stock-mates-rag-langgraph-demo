"""Read-only SEC ticker check for the company page; persists nothing and calls no model (#1350)."""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Literal

logger = logging.getLogger(__name__)

TickerCheckResult = Literal["listed", "not_listed", "could_not_check"]


class TickerCheck:
    """The SEC ticker list's symbols, one request per TTL; a failed fetch is not retried until the cooldown ends."""

    def __init__(self, provider_factory: Callable, *, clock: Callable[[], float] = time.monotonic,
                 ttl_seconds: float = 6 * 3600, cooldown_seconds: float = 30) -> None:
        self._provider_factory = provider_factory
        self._clock = clock
        self._ttl = ttl_seconds
        self._cooldown = cooldown_seconds
        self._lock = threading.Lock()
        self._symbols: frozenset[str] | None = None
        self._expires = 0.0
        self._retry_at = 0.0

    def check(self, symbol: str) -> TickerCheckResult:
        with self._lock:  # one fetch at a time; callers that wait reuse its outcome
            now = self._clock()
            if self._symbols is None or now >= self._expires:
                if now < self._retry_at:
                    return "could_not_check"
                if not self._fetch(now):
                    return "could_not_check"
            return "listed" if symbol in self._symbols else "not_listed"

    def _fetch(self, now: float) -> bool:
        try:
            provider = self._provider_factory()
            try:
                symbols = provider.fetch_ticker_symbols()
            finally:
                provider.close()
        except Exception as error:
            logger.warning("SEC ticker check unavailable: %s", type(error).__name__)
            self._retry_at = now + self._cooldown
            return False
        self._symbols, self._expires = symbols, now + self._ttl
        return True
