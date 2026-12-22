"""Strict canonical primitives owned by the research domain."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from typing import Any, TypeAlias


CanonicalJsonPrimitiveV1: TypeAlias = str | int | bool | None
CanonicalJsonValueV1: TypeAlias = (
    CanonicalJsonPrimitiveV1
    | list["CanonicalJsonValueV1"]
    | dict[str, "CanonicalJsonValueV1"]
)

_CANONICAL_UTC_TIMESTAMP_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z$"
)


def canonical_json_bytes_v1(value: CanonicalJsonValueV1) -> bytes:
    """Encode one strictly JSON-shaped value as canonical UTF-8 JSON."""

    normalized = _normalize_json_value(value)
    try:
        return json.dumps(
            normalized,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError("canonical JSON strings must be valid UTF-8") from error


def load_canonical_json_v1(raw: bytes) -> CanonicalJsonValueV1:
    """Strictly decode canonical JSON and prove an exact byte round trip."""

    if type(raw) is not bytes:
        raise TypeError("canonical JSON input must be bytes")
    if raw.startswith(b"\xef\xbb\xbf"):
        raise ValueError("canonical JSON must not contain a BOM")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError("canonical JSON must be UTF-8") from error
    try:
        decoded = json.loads(
            text,
            object_pairs_hook=_decode_unique_object,
            parse_float=_reject_json_number,
            parse_constant=_reject_json_number,
        )
    except json.JSONDecodeError as error:
        raise ValueError("canonical JSON is invalid") from error
    normalized = _normalize_json_value(decoded)
    if canonical_json_bytes_v1(normalized) != raw:
        raise ValueError("input is not canonical JSON")
    return normalized


def format_canonical_utc_timestamp_v1(value: datetime) -> str:
    """Normalize an aware datetime to UTC microseconds with a trailing ``Z``."""

    if not isinstance(value, datetime):
        raise TypeError("canonical UTC timestamp value must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("canonical UTC timestamp value must be timezone-aware")
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace(
        "+00:00", "Z"
    )


def utc(value) -> str:
    """A datetime or ISO string as a canonical UTC timestamp; a naive value is read as UTC."""
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    value = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return format_canonical_utc_timestamp_v1(value)


def parse_canonical_utc_timestamp_v1(value: str) -> datetime:
    """Parse an exact canonical UTC timestamp, rejecting normalized variants."""

    if type(value) is not str or _CANONICAL_UTC_TIMESTAMP_RE.fullmatch(value) is None:
        raise ValueError("value is not a canonical UTC timestamp")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as error:
        raise ValueError("value is not a canonical UTC timestamp") from error
    if format_canonical_utc_timestamp_v1(parsed) != value:
        raise ValueError("value is not a canonical UTC timestamp")
    return parsed


def canonical_json_digest_v1(domain: str, value: CanonicalJsonValueV1) -> str:
    """Return SHA-256 over an ASCII domain, NUL, and canonical JSON bytes."""

    if (
        type(domain) is not str
        or not domain
        or domain != domain.strip()
        or "\x00" in domain
    ):
        raise ValueError("canonical JSON digest domain is invalid")
    try:
        domain_bytes = domain.encode("ascii")
    except UnicodeEncodeError as error:
        raise ValueError("canonical JSON digest domain must be ASCII") from error
    return hashlib.sha256(
        domain_bytes + b"\x00" + canonical_json_bytes_v1(value)
    ).hexdigest()


def _normalize_json_value(value: Any) -> Any:
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is list:
        return [_normalize_json_value(item) for item in value]
    if type(value) is dict:
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            if type(key) is not str:
                raise ValueError("canonical JSON object keys must be strings")
            normalized[key] = _normalize_json_value(item)
        return normalized
    raise ValueError(f"unsupported canonical JSON value: {type(value).__name__}")


def _decode_unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate JSON object key: {key}")
        value[key] = item
    return value


def _reject_json_number(value: str) -> None:
    raise ValueError(f"unsupported canonical JSON number: {value}")


__all__ = [
    "CanonicalJsonPrimitiveV1",
    "CanonicalJsonValueV1",
    "canonical_json_bytes_v1",
    "canonical_json_digest_v1",
    "format_canonical_utc_timestamp_v1",
    "load_canonical_json_v1",
    "parse_canonical_utc_timestamp_v1",
]
