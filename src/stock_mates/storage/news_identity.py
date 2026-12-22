from __future__ import annotations

import hashlib
import json
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final
from urllib.parse import SplitResult, urlsplit, urlunsplit


NEWS_IDENTITY_VERSION: Final = "news-item-identity.v1"
LEGACY_NEWS_PROVIDER: Final = "legacy.news-intel.unknown"


@dataclass(frozen=True)
class NewsIdentity:
    version: str
    digest: str
    canonical_fields: dict[str, str | None]


def build_news_identity(
    *,
    provider: str,
    symbol: str,
    source: str,
    headline: str,
    published_at: datetime | None,
    source_url: str | None,
) -> NewsIdentity:
    fields = {
        "headline": _normalize_text(headline, casefold=False),
        "provider": _normalize_text(provider, casefold=False).lower(),
        "published_at": _normalize_timestamp(published_at),
        "source": _normalize_text(source, casefold=True),
        "source_url": _normalize_url(source_url),
        "symbol": symbol.strip().upper(),
    }
    payload = {
        "identity_version": NEWS_IDENTITY_VERSION,
        **fields,
    }
    canonical_json = json.dumps(
        payload,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    digest = hashlib.sha256(
        NEWS_IDENTITY_VERSION.encode("utf-8") + b"\x00" + canonical_json
    ).hexdigest()
    return NewsIdentity(
        version=NEWS_IDENTITY_VERSION,
        digest=digest,
        canonical_fields=fields,
    )


def _normalize_text(value: str, *, casefold: bool) -> str:
    normalized = " ".join(unicodedata.normalize("NFC", value).strip().split())
    return normalized.casefold() if casefold else normalized


def _normalize_timestamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    else:
        value = value.astimezone(UTC)
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _normalize_url(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    raw = value.strip()
    try:
        parsed = urlsplit(raw)
        if not parsed.scheme or not parsed.hostname:
            return raw
        port = parsed.port
        hostname = parsed.hostname.lower()
        if ":" in hostname and not hostname.startswith("["):
            hostname = f"[{hostname}]"
        userinfo = ""
        if parsed.username is not None:
            userinfo = parsed.username
            if parsed.password is not None:
                userinfo += f":{parsed.password}"
            userinfo += "@"
        include_port = port is not None and not (
            (parsed.scheme.lower() == "http" and port == 80)
            or (parsed.scheme.lower() == "https" and port == 443)
        )
        netloc = f"{userinfo}{hostname}"
        if include_port:
            netloc += f":{port}"
        normalized = SplitResult(
            scheme=parsed.scheme.lower(),
            netloc=netloc,
            path=parsed.path,
            query=parsed.query,
            fragment="",
        )
        return urlunsplit(normalized)
    except (UnicodeError, ValueError):
        return raw
